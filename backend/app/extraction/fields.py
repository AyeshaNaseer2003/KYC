"""Structured field extraction from OCR lines.

Strategy (in priority order):

1. **Labelled fields** - "Name", "Date of Birth", "Date of Expiry", "ID No" ...
   The value is taken from the remainder of the label line or, if empty, from
   the following line (common on national ID cards such as the Pakistani CNIC,
   where the label sits above the value). Several date labels on one line are
   matched, in order, against the dates on that line or the next one.
2. **Known ID formats** anywhere in the text (CNIC, Aadhaar, Emirates ID).
3. **MRZ** - if present and its check digits are valid, it fills any missing
   field, and every field is cross-checked against the printed text.
4. **Unlabelled dates** - the earliest plausible birth date and a future expiry.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from app.extraction.dates import find_dates
from app.extraction.id_formats import is_plausible_id, match_format, normalize_id, search_known_formats
from app.extraction.mrz import MrzData, find_mrz
from app.schemas.verification import DocumentFields
from app.vision.ocr import OcrLine, group_rows

_RELATIVE = re.compile(r"\b(FATHER|HUSBAND|MOTHER|SPOUSE|GUARDIAN|PARENT)")

TEXT_LABELS: dict[str, re.Pattern[str]] = {
    "surname": re.compile(r"\b(SURNAME|LAST\s*NAME|FAMILY\s*NAME)\b"),
    "given_names": re.compile(r"\b(GIVEN\s*NAMES?|FIRST\s*NAMES?|FORENAMES?)\b"),
    "full_name": re.compile(r"\b(FULL\s*NAME|NAME)\b"),
    "id_number": re.compile(
        r"\b(IDENTITY\s*(CARD\s*)?(NUMBER|NO)|ID\s*(CARD\s*)?(NUMBER|NO|#)|C?NIC\s*(NUMBER|NO)?"
        r"|DOCUMENT\s*(NUMBER|NO)|DOC\.?\s*NO|CARD\s*(NUMBER|NO)|PERSONAL\s*(NUMBER|NO)"
        r"|PASSPORT\s*(NUMBER|NO))\b\.?"
    ),
    "nationality": re.compile(r"\b(NATIONALITY|CITIZENSHIP)\b"),
    "sex": re.compile(r"\b(SEX|GENDER)\b"),
}

DATE_LABELS: dict[str, re.Pattern[str]] = {
    "date_of_birth": re.compile(r"\b(DATE\s*OF\s*BIRTH|BIRTH\s*DATE|D\.?O\.?B\b\.?|BORN)"),
    "expiry_date": re.compile(
        r"\b(DATE\s*OF\s*EXPIRY|DATE\s*OF\s*EXPIRATION|EXPIRY\s*DATE|EXPIRATION|EXPIRY|EXPIRES"
        r"|EXP\.?\s*DATE|VALID\s*(UNTIL|THRU|TILL|TO))\b"
    ),
    "issue_date": re.compile(r"\b(DATE\s*OF\s*ISSUE|ISSUE\s*DATE|ISSUED(\s*ON)?|D\.?O\.?I\b\.?)"),
}

ALL_LABELS = [*TEXT_LABELS.values(), *DATE_LABELS.values()]
_NAME_VALUE = re.compile(r"^[A-Z][A-Z .'\-]{1,58}[A-Z.]$")
_SEX_VALUE = re.compile(r"\b(MALE|FEMALE|M|F|X)\b")


@dataclass
class ExtractionResult:
    fields: DocumentFields
    confidence: dict[str, float] = field(default_factory=dict)
    mrz: MrzData | None = None
    mrz_consistency: dict[str, bool] = field(default_factory=dict)
    id_format: str | None = None


def _strip_label(line: str, match: re.Match) -> str:
    return line[match.end() :].strip(" :;.-_|/\\")


def _is_label_line(line: str) -> bool:
    return any(rx.search(line) for rx in ALL_LABELS)


def _clean_name(value: str) -> str | None:
    value = re.sub(r"[^A-Z .'\-]", "", value.upper()).strip(" .-")
    value = re.sub(r"\s+", " ", value)
    if not _NAME_VALUE.match(value) or sum(ch.isalpha() for ch in value) < 3:
        return None
    if _is_label_line(value):
        return None
    return value


def _extract_id_token(value: str) -> str | None:
    known = search_known_formats(value)
    if known:
        return known[0]
    for token in re.split(r"\s+", value.upper()):
        token = normalize_id(token)
        if is_plausible_id(token) and not find_dates(token):
            return token
    return None


def _squash(value: str) -> str:
    return re.sub(r"[^A-Z]", "", value.upper())


def _names_overlap(a: str, b: str) -> bool:
    """Token overlap, tolerant of OCR engines that drop the spaces between words."""
    if _squash(a) and _squash(a) == _squash(b):
        return True
    ta, tb = set(a.upper().split()), set(b.upper().split())
    return bool(ta and tb) and len(ta & tb) / min(len(ta), len(tb)) >= 0.5


@dataclass
class _Segment:
    """One OCR text box with its position in the visual layout."""

    text: str  # upper-cased
    conf: float
    x0: float
    x1: float
    row: int
    col: int


def _layout(lines: list[OcrLine]) -> list[list[_Segment]]:
    usable = [ln for ln in lines if ln.text.strip()]
    return [
        [
            _Segment(ln.text.strip().upper(), ln.confidence, ln.box[0], ln.box[0] + ln.box[2], r, c)
            for c, ln in enumerate(row)
        ]
        for r, row in enumerate(group_rows(usable))
    ]


def _right_of(rows: list[list[_Segment]], seg: _Segment) -> _Segment | None:
    row = rows[seg.row]
    return row[seg.col + 1] if seg.col + 1 < len(row) else None


def _below(rows: list[list[_Segment]], seg: _Segment) -> _Segment | None:
    """The box in the next row that sits under ``seg`` (column-aware)."""
    if seg.row + 1 >= len(rows):
        return None
    candidates = rows[seg.row + 1]
    best, best_overlap = None, 0.0
    for cand in candidates:
        overlap = min(seg.x1, cand.x1) - max(seg.x0, cand.x0)
        if overlap > best_overlap:
            best, best_overlap = cand, overlap
    if best is None:
        nearest = min(candidates, key=lambda c: abs(c.x0 - seg.x0))
        if abs(nearest.x0 - seg.x0) <= max(seg.x1 - seg.x0, 50.0):
            best = nearest
    return best


def _value_sources(rows: list[list[_Segment]], seg: _Segment) -> list[_Segment]:
    """Where a label's value may be: the box to its right, then the box below it."""
    sources = []
    for neighbour in (_right_of(rows, seg), _below(rows, seg)):
        if neighbour is not None and not _is_label_line(neighbour.text):
            sources.append(neighbour)
    return sources


def extract_fields(lines: list[OcrLine], today: date) -> ExtractionResult:
    rows = _layout(lines)
    segments = [seg for row in rows for seg in row]
    texts = [seg.text for seg in segments]
    values: dict[str, object] = {}
    confidence: dict[str, float] = {}

    def assign(name: str, value: object, conf: float) -> None:
        if value and name not in values:
            values[name] = value
            confidence[name] = round(float(conf), 3)

    for seg in segments:
        line = seg.text
        # ---- dates: possibly several labels in one box ---------------------
        hits = sorted((m.start(), m.end(), name) for name, rx in DATE_LABELS.items() for m in rx.finditer(line))
        if hits:
            line_dates = find_dates(line)
            pending: list[str] = []
            for k, (_, end, name) in enumerate(hits):
                limit = hits[k + 1][0] if k + 1 < len(hits) else len(line)
                in_line = [d for d in line_dates if end <= d.start < limit]
                if in_line:
                    assign(name, in_line[0].value, seg.conf)
                else:
                    pending.append(name)
            for source in _value_sources(rows, seg):
                if not pending:
                    break
                found = find_dates(source.text)
                if len(found) < len(pending) and source.row == seg.row + 1:
                    # values split over several boxes: read the whole next row in order
                    found = find_dates("   ".join(s.text for s in rows[source.row]))
                for name, value in zip(list(pending), found, strict=False):
                    assign(name, value.value, source.conf)
                    pending.remove(name)

        # ---- text fields --------------------------------------------------
        if _RELATIVE.search(line):
            continue  # "Father Name" etc. must not be read as the holder's name
        for name, rx in TEXT_LABELS.items():
            m = rx.search(line)
            if not m:
                continue
            if name == "full_name" and (TEXT_LABELS["surname"].search(line) or TEXT_LABELS["given_names"].search(line)):
                continue
            remainder = _strip_label(line, m)
            candidates = [(remainder, seg.conf)] if remainder else []
            candidates += [(s.text, s.conf) for s in _value_sources(rows, seg)]
            for raw, conf in candidates:
                if name in ("full_name", "surname", "given_names"):
                    parsed: object = _clean_name(raw)
                elif name == "id_number":
                    parsed = _extract_id_token(raw)
                elif name == "sex":
                    sm = _SEX_VALUE.search(raw)
                    parsed = sm.group(1)[0] if sm else None
                else:  # nationality
                    word = re.sub(r"[^A-Z ]", "", raw).strip()
                    parsed = word if 3 <= len(word) <= 30 else None
                if parsed:
                    assign(name, parsed, conf)
                    break

    # Combine "surname" + "given names" when no single full-name label exists.
    if "full_name" not in values and ("surname" in values or "given_names" in values):
        parts = [str(values.get("given_names", "")), str(values.get("surname", ""))]
        conf = min(confidence.get("surname", 1.0), confidence.get("given_names", 1.0))
        assign("full_name", " ".join(p for p in parts if p), conf)

    # Known ID formats anywhere in the text.
    joined = "\n".join(texts)
    known = search_known_formats(joined)
    if known and "id_number" not in values:
        digits = known[0].replace("-", "")
        source = next((s for s in segments if digits in s.text.replace(" ", "").replace("-", "")), None)
        assign("id_number", known[0], source.conf if source else 0.5)

    # MRZ: fill gaps and cross-check the printed (VIZ) values.
    mrz = find_mrz(texts, today)
    consistency: dict[str, bool] = {}
    if mrz is not None:
        mrz_conf = 0.99 if mrz.valid else 0.6
        if "id_number" in values:
            viz = re.sub(r"[^A-Z0-9]", "", str(values["id_number"]))
            consistency["id_number"] = viz.startswith(mrz.document_number) or mrz.document_number.startswith(viz)
        if "date_of_birth" in values and mrz.birth_date:
            consistency["date_of_birth"] = values["date_of_birth"] == mrz.birth_date
        if "expiry_date" in values and mrz.expiry_date:
            consistency["expiry_date"] = values["expiry_date"] == mrz.expiry_date
        if "full_name" in values and mrz.full_name:
            consistency["full_name"] = _names_overlap(str(values["full_name"]), mrz.full_name)
            if mrz.valid and _squash(str(values["full_name"])) == _squash(mrz.full_name):
                values["full_name"] = mrz.full_name  # restore word spacing from the MRZ
        assign("id_number", mrz.document_number, mrz_conf)
        assign("full_name", mrz.full_name, mrz_conf)
        assign("date_of_birth", mrz.birth_date, mrz_conf)
        assign("expiry_date", mrz.expiry_date, mrz_conf)
        assign("nationality", mrz.nationality, mrz_conf)
        assign("sex", mrz.sex, mrz_conf)

    # Unlabelled dates as a last resort (conservative: never invent a past expiry).
    all_dates = [d.value for t in texts for d in find_dates(t)]
    used = {values.get("date_of_birth"), values.get("expiry_date"), values.get("issue_date")}
    free = sorted(d for d in all_dates if d not in used)
    if "date_of_birth" not in values:
        births = [d for d in free if d <= today - timedelta(days=365 * 10)]
        if births:
            assign("date_of_birth", births[0], 0.5)
    if "expiry_date" not in values:
        future = [d for d in free if d > today]
        if future:
            assign("expiry_date", future[-1], 0.5)

    id_number = values.get("id_number")
    id_format = match_format(str(id_number)) if id_number else None
    if mrz is not None:
        doc_type = "passport" if mrz.format == "TD3" else "national_id"
    elif "PASSPORT" in joined:
        doc_type = "passport"
    elif "DRIVING" in joined or "DRIVER" in joined:
        doc_type = "driving_license"
    elif id_format or "IDENTITY" in joined or "NATIONAL" in joined:
        doc_type = "national_id"
    else:
        doc_type = "unknown"

    fields = DocumentFields(
        full_name=values.get("full_name"),  # type: ignore[arg-type]
        id_number=id_number,  # type: ignore[arg-type]
        date_of_birth=values.get("date_of_birth"),  # type: ignore[arg-type]
        expiry_date=values.get("expiry_date"),  # type: ignore[arg-type]
        issue_date=values.get("issue_date"),  # type: ignore[arg-type]
        nationality=values.get("nationality"),  # type: ignore[arg-type]
        sex=values.get("sex"),  # type: ignore[arg-type]
        document_type=doc_type,
    )
    public_conf = {k: v for k, v in confidence.items() if k not in ("surname", "given_names")}
    return ExtractionResult(fields, public_conf, mrz, consistency, id_format)
