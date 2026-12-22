"""Date parsing for text read from identity documents."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

MONTHS = {
    "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
    "JUL": 7, "AUG": 8, "SEP": 9, "SEPT": 9, "OCT": 10, "NOV": 11, "DEC": 12,
}  # fmt: skip

_SEP = r"[./\-\s]"
_NUMERIC_DMY = re.compile(rf"(?<!\d)(\d{{1,2}}){_SEP}(\d{{1,2}}){_SEP}(\d{{4}})(?!\d)")
_NUMERIC_DMY_GLUED = re.compile(rf"(?<!\d)(\d{{1,2}}){_SEP}(\d{{2}})(\d{{4}})(?!\d)")  # 14.081994 (OCR lost a dot)
_NUMERIC_YMD = re.compile(rf"(?<!\d)(\d{{4}}){_SEP}(\d{{1,2}}){_SEP}(\d{{1,2}})(?!\d)")
_TEXT_DMY = re.compile(r"(?<!\d)(\d{1,2})\s*[-./ ]?\s*([A-Z]{3,4})[A-Z]*\.?\s*[-./ ]?\s*(\d{4})(?!\d)")
_TEXT_MDY = re.compile(r"\b([A-Z]{3,4})[A-Z]*\.?\s+(\d{1,2}),?\s+(\d{4})(?!\d)")


@dataclass(frozen=True)
class FoundDate:
    value: date
    start: int
    end: int


def _safe_date(year: int, month: int, day: int) -> date | None:
    if not (1900 <= year <= 2100):
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def find_dates(text: str) -> list[FoundDate]:
    """Find all dates in ``text`` (day-first convention), in order of appearance."""
    upper = text.upper()
    found: list[FoundDate] = []
    taken: list[tuple[int, int]] = []

    def add(value: date | None, m: re.Match) -> None:
        if value is None:
            return
        if any(not (m.end() <= s or m.start() >= e) for s, e in taken):
            return
        taken.append((m.start(), m.end()))
        found.append(FoundDate(value, m.start(), m.end()))

    for m in _NUMERIC_YMD.finditer(upper):
        add(_safe_date(int(m[1]), int(m[2]), int(m[3])), m)
    for pattern in (_NUMERIC_DMY, _NUMERIC_DMY_GLUED):
        for m in pattern.finditer(upper):
            day, month, year = int(m[1]), int(m[2]), int(m[3])
            if month > 12 and day <= 12:  # clearly month-first (US style)
                day, month = month, day
            add(_safe_date(year, month, day), m)
    for m in _TEXT_DMY.finditer(upper):
        month = MONTHS.get(m[2][:4]) or MONTHS.get(m[2][:3])
        if month:
            add(_safe_date(int(m[3]), month, int(m[1])), m)
    for m in _TEXT_MDY.finditer(upper):
        month = MONTHS.get(m[1][:4]) or MONTHS.get(m[1][:3])
        if month:
            add(_safe_date(int(m[3]), month, int(m[2])), m)
    return sorted(found, key=lambda f: f.start)


def parse_date(text: str) -> date | None:
    dates = find_dates(text)
    return dates[0].value if dates else None


def parse_mrz_date(yymmdd: str, *, is_expiry: bool, today: date) -> date | None:
    """Convert an MRZ ``YYMMDD`` date to a full date using a sliding century."""
    if not re.fullmatch(r"\d{6}", yymmdd):
        return None
    yy, mm, dd = int(yymmdd[:2]), int(yymmdd[2:4]), int(yymmdd[4:6])
    century = (today.year // 100) * 100
    year = century + yy
    if is_expiry:
        if year < today.year - 50:
            year += 100
    elif year > today.year:
        year -= 100
    return _safe_date(year, mm, dd)


def age_on(birth: date, today: date) -> int:
    return today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))
