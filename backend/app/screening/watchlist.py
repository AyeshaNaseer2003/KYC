"""Local sanctions watchlist: building it from official sources and matching names against it.

Sources (public, free to use, refreshed by ``scripts/download_watchlists.py``):

* **OFAC SDN** - the US Treasury Specially Designated Nationals list
  (``SDN.CSV`` + ``ALT.CSV`` aliases). Individuals only.
* **UN Security Council Consolidated List** (``consolidated.xml``). Individuals only.

Matching is deliberately conservative, because every hit sends a genuine
customer to manual review:

1. names are normalised (accents folded, punctuation removed, upper case);
2. the words of the two names are paired in any order (documents and lists
   order names differently); every word must resemble its partner - one
   misread letter, or 0.80 similarity for longer words - so MARY HUSSAIN never
   matches OMAR HUSSAIN;
3. a *full-name* match needs a paired similarity of at least the threshold
   (default 0.90); names whose words were merged or split by OCR are compared
   whole, and with spaces removed they must be near-identical (0.95+);
4. weaker evidence - a name up to 0.05 below the threshold, or a *partial*
   name such as a missing middle name - counts only when the date of birth
   confirms it;
5. a candidate whose listed date of birth contradicts the document's is dropped.

A match is a lead for a compliance officer, never a decision: it sends the case
to manual review and the reviewer confirms or clears it.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import re
import threading
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from app.schemas.common import ComponentHealth
from app.schemas.verification import WatchlistMatch
from app.screening.names import compare_birth_date, normalize_name

logger = logging.getLogger(__name__)

WATCHLIST_FILE = "watchlist.json"
OFAC_ENTRY_URL = "https://sanctionssearch.ofac.treas.gov/Details.aspx?id={}"
UN_LIST_URL = "https://main.un.org/securitycouncil/en/content/un-sc-consolidated-list"
MIN_NAME_CHARS = 5  # shorter names match far too many entries to be useful
DOB_RELIEF = 5.0  # points of name similarity a confirmed date of birth makes up for
WORD_FLOOR = 80.0  # a word more than one edit away must be at least this similar
MAX_MATCHES = 10


# ----------------------------------------------------------------------
# Building the index from the official files
# ----------------------------------------------------------------------
def _clean(value: str | None) -> str:
    value = (value or "").strip()
    return "" if value == "-0-" else value


def _ofac_birth_dates(remarks: str) -> list[str]:
    """``DOB 10 Dec 1948; DOB circa 1950; DOB 1960 to 1962`` -> the raw date texts."""
    return [m.strip() for m in re.findall(r"\bDOB ([^;]+)", remarks)]


def parse_ofac(sdn_csv: str, alt_csv: str = "") -> list[dict[str, Any]]:
    """Individuals from the OFAC SDN list, with their aliases.

    Columns of SDN.CSV: ent_num, SDN_Name, SDN_Type, Program, Title, Call_Sign,
    Vess_type, Tonnage, GRT, Vess_flag, Vess_owner, Remarks.
    Columns of ALT.CSV: ent_num, alt_num, alt_type, alt_name, alt_remarks.
    """
    entries: dict[str, dict[str, Any]] = {}
    for row in csv.reader(io.StringIO(sdn_csv)):
        if len(row) < 12 or _clean(row[2]).lower() != "individual":
            continue
        ent = row[0].strip()
        remarks = _clean(row[11])
        entries[ent] = {
            "id": f"ofac-{ent}",
            "list": "OFAC SDN",
            "category": "sanctions",
            "name": _clean(row[1]),
            "aliases": [],
            "birth_dates": _ofac_birth_dates(remarks),
            "programs": [p.strip() for p in _clean(row[3]).strip("[]").split("] [") if p.strip()],
            "url": OFAC_ENTRY_URL.format(ent),
        }
    for row in csv.reader(io.StringIO(alt_csv)):
        if len(row) >= 4 and row[0].strip() in entries:
            alias = _clean(row[3])
            if alias:
                entries[row[0].strip()]["aliases"].append(alias)
    return list(entries.values())


def _text(node: ElementTree.Element | None, tag: str) -> str:
    child = node.find(tag) if node is not None else None
    return (child.text or "").strip() if child is not None and child.text else ""


def _un_birth_dates(individual: ElementTree.Element) -> list[str]:
    dates = []
    for dob in individual.findall("INDIVIDUAL_DATE_OF_BIRTH"):
        kind = _text(dob, "TYPE_OF_DATE").upper()
        exact, year = _text(dob, "DATE"), _text(dob, "YEAR")
        start, end = _text(dob, "FROM_YEAR"), _text(dob, "TO_YEAR")
        if exact:
            dates.append(exact[:10])
        elif start and end:
            dates.append(f"{start}/{end}")
        elif year:
            dates.append(f"circa {year}" if kind == "APPROXIMATELY" else year)
    return dates


def parse_un(xml_bytes: bytes) -> list[dict[str, Any]]:
    """Individuals from the UN Security Council Consolidated List XML."""
    # The file comes from the UN over HTTPS; Python's bundled expat (>= 2.4.1)
    # also refuses entity-expansion bombs.
    root = ElementTree.fromstring(xml_bytes)  # noqa: S314
    entries = []
    for individual in root.iter("INDIVIDUAL"):
        parts = [_text(individual, t) for t in ("FIRST_NAME", "SECOND_NAME", "THIRD_NAME", "FOURTH_NAME")]
        name = " ".join(p for p in parts if p)
        if not name:
            continue
        aliases = []
        for alias in individual.findall("INDIVIDUAL_ALIAS"):
            # "Low" quality aliases are vague nicknames that match far too widely.
            if _text(alias, "QUALITY").lower() != "low" and _text(alias, "ALIAS_NAME"):
                aliases.append(_text(alias, "ALIAS_NAME"))
        reference = _text(individual, "REFERENCE_NUMBER") or _text(individual, "DATAID")
        entries.append(
            {
                "id": f"un-{reference}",
                "list": "UN Consolidated",
                "category": "sanctions",
                "name": name,
                "aliases": aliases,
                "birth_dates": _un_birth_dates(individual),
                "programs": [_text(individual, "UN_LIST_TYPE")] if _text(individual, "UN_LIST_TYPE") else [],
                "url": UN_LIST_URL,
            }
        )
    return entries


# ----------------------------------------------------------------------
# Matching
# ----------------------------------------------------------------------
def words_resemble(a: str, b: str) -> bool:
    """One misread letter apart, or at least ``WORD_FLOOR`` similar for longer words."""
    from rapidfuzz import fuzz
    from rapidfuzz.distance import Levenshtein

    return Levenshtein.distance(a, b) <= 1 or fuzz.ratio(a, b) >= WORD_FLOOR


def align_words(query_words: list[str], listed_words: list[str]) -> list[tuple[str, str]] | None:
    """Pair every word of the shorter name with a distinct, resembling word of the longer one.

    Word order is ignored (documents and lists order names differently). Returns
    ``None`` when some word has no resembling partner: a whole-name score can be
    high while one word - often the first name - is entirely different
    (MARY HUSSAIN vs OMAR HUSSAIN).
    """
    from rapidfuzz import fuzz

    shorter, longer = sorted((query_words, listed_words), key=len)
    unused = list(longer)
    pairs = []
    for word in sorted(shorter, key=len, reverse=True):  # long words first: they pair least ambiguously
        if not unused:
            return None
        best = max(range(len(unused)), key=lambda i: fuzz.ratio(word, unused[i]))
        if not words_resemble(word, unused[best]):
            return None
        pairs.append((word, unused.pop(best)))
    return pairs


def aligned_similarity(pairs: list[tuple[str, str]]) -> float:
    """Similarity (0-100) of two names once their words are paired up."""
    from rapidfuzz import fuzz

    return fuzz.ratio(" ".join(a for a, _ in pairs), " ".join(b for _, b in pairs))


@dataclass
class WatchlistIndex:
    entries: list[dict[str, Any]]
    sources: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._names: list[str] = []  # normalised name variants
        self._words: list[list[str]] = []
        self._name_owner: list[int] = []  # variant -> entry
        self._compact: list[str] = []  # variants with spaces removed, in both word orders
        self._compact_variant: list[int] = []
        self._word_variants: dict[str, set[int]] = {}  # word -> variants containing it
        for index, entry in enumerate(self.entries):
            for raw in [entry["name"], *entry.get("aliases", [])]:
                norm = normalize_name(raw)
                if len(norm.replace(" ", "")) < MIN_NAME_CHARS:
                    continue
                variant = len(self._names)
                words = norm.split()
                self._names.append(norm)
                self._words.append(words)
                self._name_owner.append(index)
                for order in {"".join(words), "".join(reversed(words))}:
                    self._compact.append(order)
                    self._compact_variant.append(variant)
                for word in words:
                    self._word_variants.setdefault(word, set()).add(variant)
        self._vocabulary = list(self._word_variants)

    @classmethod
    def load(cls, path: Path) -> WatchlistIndex:
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(entries=data["entries"], sources=data.get("sources", []))

    @property
    def size(self) -> int:
        return len(self.entries)

    def list_labels(self) -> list[str]:
        return [f"{s['name']} ({s.get('retrieved', '')[:10]})".replace(" ()", "") for s in self.sources]

    def _variants_with_every_word(self, query_words: list[str]) -> set[int]:
        """Variants that contain a resembling word for every query word (an inverted-index lookup)."""
        from rapidfuzz import fuzz, process

        found: set[int] | None = None
        for word in set(query_words):
            similar = process.extract(word, self._vocabulary, scorer=fuzz.ratio, score_cutoff=60, limit=None)
            variants: set[int] = set()
            for candidate, _, _ in similar:
                if words_resemble(word, candidate):
                    variants |= self._word_variants[candidate]
            found = variants if found is None else found & variants
            if not found:
                return set()
        return found or set()

    def search(self, name: str, birth_date: date | None, threshold: float = 0.90) -> list[WatchlistMatch]:
        from rapidfuzz import fuzz, process

        query = normalize_name(name)
        query_words = query.split()
        compact = query.replace(" ", "")
        if len(compact) < MIN_NAME_CHARS:
            return []
        cutoff = threshold * 100
        scores: dict[int, float] = {}  # variant -> name similarity (0-100)
        strong: set[int] = set()  # name evidence that stands on its own; the rest needs the birth date

        def consider(variant: int, score: float, *, is_strong: bool) -> None:
            scores[variant] = max(scores.get(variant, 0.0), score)
            if is_strong:
                strong.add(variant)

        # 1. Same number of words, paired in any order, each resembling its partner.
        for variant in self._variants_with_every_word(query_words):
            words = self._words[variant]
            if len(words) != len(query_words) or (pairs := align_words(query_words, words)) is None:
                continue
            score = aligned_similarity(pairs)
            if score >= cutoff - DOB_RELIEF:
                consider(variant, score, is_strong=score >= cutoff)

        # 2. Word boundaries differ (OCR merged or split words): whole-name comparisons.
        for _, score, variant in process.extract(
            query, self._names, scorer=fuzz.token_sort_ratio, score_cutoff=cutoff, limit=50
        ):
            if len(self._words[variant]) != len(query_words) and align_words(query_words, self._words[variant]):
                consider(variant, score, is_strong=True)
        # Without word boundaries one edit can swap a first name (MARYHUSSAIN vs
        # OMARHUSSAIN), so the space-free comparison is stricter and gets no
        # allowance for a confirmed birth date.
        compact_cutoff = max(cutoff, 95.0)
        for _, score, i in process.extract(
            compact, self._compact, scorer=fuzz.ratio, score_cutoff=compact_cutoff, limit=50
        ):
            consider(self._compact_variant[i], score, is_strong=True)

        # 3. Partial name: every word of the shorter name appears in the longer one.
        if len(set(query_words)) >= 2:
            for variant in self._variants_with_every_word(query_words) | set(scores):
                listed = set(self._words[variant])
                shorter, longer = sorted((set(query_words), listed), key=len)
                if variant not in scores and len(shorter) >= 2 and shorter < longer:
                    consider(variant, cutoff, is_strong=False)

        needs_dob = set(scores) - strong
        best: dict[int, WatchlistMatch] = {}
        for variant, score in scores.items():
            entry = self.entries[self._name_owner[variant]]
            dob_match = compare_birth_date(birth_date, entry.get("birth_dates", []))
            if dob_match is False or (variant in needs_dob and dob_match is not True):
                continue
            match = WatchlistMatch(
                list_name=entry["list"],
                category=entry.get("category", "sanctions"),
                entry_id=entry["id"],
                listed_name=entry["name"],
                matched_name=self._names[variant],
                score=round(score / 100, 4),
                birth_dates=entry.get("birth_dates", [])[:6],
                birth_date_match=dob_match,
                programs=entry.get("programs", []),
                url=entry.get("url"),
            )
            owner = self._name_owner[variant]
            if owner not in best or match.score > best[owner].score:
                best[owner] = match
        ranked = sorted(best.values(), key=lambda m: (m.birth_date_match is True, m.score), reverse=True)
        return ranked[:MAX_MATCHES]


class LocalWatchlistProvider:
    """Screens names against the watchlist file built by ``scripts/download_watchlists.py``."""

    name = "local-watchlist"

    def __init__(self, path: Path, threshold: float = 0.90):
        self.path = path
        self.threshold = threshold
        self._index: WatchlistIndex | None = None
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        return self.path.exists()

    def index(self) -> WatchlistIndex:
        with self._lock:
            if self._index is None:
                self._index = WatchlistIndex.load(self.path)
                logger.info("Loaded watchlist with %d entries from %s", self._index.size, self.path)
            return self._index

    @property
    def lists(self) -> list[str]:
        return self.index().list_labels() if self.available else []

    async def screen(self, name: str, birth_date: date | None) -> list[WatchlistMatch]:
        import asyncio

        return await asyncio.to_thread(lambda: self.index().search(name, birth_date, self.threshold))

    def health(self) -> ComponentHealth:
        if not self.available:
            return ComponentHealth(
                name=self.name, available=False, detail="Run scripts/download_watchlists.py to enable screening"
            )
        try:
            index = self.index()
        except Exception as exc:  # noqa: BLE001 - a corrupt file must not break /health
            return ComponentHealth(name=self.name, available=False, detail=f"Watchlist file unreadable: {exc}")
        return ComponentHealth(
            name=self.name, available=True, detail=f"{index.size} entries: {', '.join(index.list_labels())}"
        )
