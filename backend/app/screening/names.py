"""Name and birth-date normalisation shared by the watchlist builder and matcher."""

from __future__ import annotations

import calendar
import re
import unicodedata
from dataclasses import dataclass
from datetime import date

_NON_ALNUM = re.compile(r"[^0-9A-Z]+")


def normalize_name(text: str | None) -> str:
    """Upper-case ASCII letters and digits separated by single spaces.

    Accents are folded (``MÜLLER`` -> ``MULLER``) and punctuation becomes a
    separator, so ``AL-ZAWAHIRI, Ayman`` -> ``AL ZAWAHIRI AYMAN``. Non-Latin
    scripts are dropped: OCR on Latin-script documents never produces them.
    """
    if not text:
        return ""
    folded = unicodedata.normalize("NFKD", text)
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    return _NON_ALNUM.sub(" ", folded.upper()).strip()


@dataclass(frozen=True)
class DateRange:
    start: date
    end: date

    def contains(self, value: date) -> bool:
        return self.start <= value <= self.end


_MONTHS = {name.upper(): i for i, name in enumerate(calendar.month_abbr) if name}


def _year_range(first: int, last: int) -> DateRange | None:
    if not (1800 <= first <= last <= 2100):
        return None
    return DateRange(date(first, 1, 1), date(last, 12, 31))


def _month_range(year: int, month: int) -> DateRange:
    return DateRange(date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1]))


def parse_birth_date(text: str | None) -> DateRange | None:
    """Parse the birth-date notations used by OFAC, the UN list and OpenSanctions.

    Accepted: ``1948-12-10``, ``1960-01``, ``1960``, ``1959/1961`` (an interval),
    ``10 Dec 1948``, ``Dec 1948``, ``circa 1960`` (+/- one year), and a range of
    any two of these joined by ``to``, such as ``1960 to 1962`` or
    ``01 Jan 1986 to 31 Dec 1987``. Anything else returns ``None``.
    """
    if not text:
        return None
    value = text.strip().upper().rstrip(".")
    if " TO " in value:
        left, right = (parse_birth_date(part) for part in value.split(" TO ", 1))
        if left is None or right is None or right.end < left.start:
            return None
        return DateRange(left.start, right.end)
    circa = value.startswith(("CIRCA ", "ABOUT ", "APPROX"))
    if circa:
        value = value.split(" ", 1)[1].strip() if " " in value else ""
    try:
        if m := re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", value):
            day = date(int(m[1]), int(m[2]), int(m[3]))
            return DateRange(day, day)
        if m := re.fullmatch(r"(\d{4})-(\d{2})", value):
            return _month_range(int(m[1]), int(m[2]))
        if m := re.fullmatch(r"(\d{4})\s*(?:/|TO|-)\s*(\d{4})", value):
            return _year_range(int(m[1]), int(m[2]))
        if m := re.fullmatch(r"(\d{1,2}) ([A-Z]{3}) (\d{4})", value):
            day = date(int(m[3]), _MONTHS[m[2]], int(m[1]))
            return DateRange(day, day)
        if m := re.fullmatch(r"([A-Z]{3}) (\d{4})", value):
            return _month_range(int(m[2]), _MONTHS[m[1]])
        if m := re.fullmatch(r"(\d{4})", value):
            year = int(m[1])
            return _year_range(year - 1, year + 1) if circa else _year_range(year, year)
    except (KeyError, ValueError):
        return None
    return None


def compare_birth_date(value: date | None, listed: list[str]) -> bool | None:
    """``True``/``False`` when the dates can be compared, ``None`` when either side is unknown."""
    if value is None:
        return None
    ranges = [r for r in (parse_birth_date(text) for text in listed) if r is not None]
    if not ranges:
        return None
    return any(r.contains(value) for r in ranges)
