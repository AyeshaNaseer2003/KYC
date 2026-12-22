"""Machine Readable Zone (ICAO Doc 9303) detection, parsing and check-digit validation.

Supported formats:

* TD1 - ID cards: 3 lines x 30 characters
* TD3 - passports: 2 lines x 44 characters

Check digits are what make the MRZ valuable for fraud detection: an edited
document number or birth date breaks the checksum unless the forger also
recomputes it, and a recomputed MRZ then has to agree with the printed text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from app.extraction.dates import parse_mrz_date

_MRZ_CHARS = re.compile(r"^[A-Z0-9<]+$")
_WEIGHTS = (7, 3, 1)


def char_value(ch: str) -> int:
    if ch.isdigit():
        return int(ch)
    if "A" <= ch <= "Z":
        return ord(ch) - ord("A") + 10
    if ch == "<":
        return 0
    raise ValueError(f"Invalid MRZ character: {ch!r}")


def check_digit(data: str) -> int:
    return sum(char_value(ch) * _WEIGHTS[i % 3] for i, ch in enumerate(data)) % 10


def verify(data: str, digit: str) -> bool:
    if digit == "<":  # an empty optional field may use '<' as its check digit
        return set(data) <= {"<"}
    return digit.isdigit() and check_digit(data) == int(digit)


@dataclass
class MrzData:
    format: str
    document_type: str
    issuing_country: str
    document_number: str
    surname: str
    given_names: str
    nationality: str
    birth_date: date | None
    expiry_date: date | None
    sex: str
    checks: dict[str, bool] = field(default_factory=dict)

    @property
    def valid(self) -> bool:
        return bool(self.checks) and all(self.checks.values())

    @property
    def full_name(self) -> str:
        return " ".join(p for p in (self.given_names, self.surname) if p).strip()


def normalize_mrz_line(text: str) -> str:
    cleaned = text.upper().replace(" ", "").replace("«", "<").replace("‹", "<")
    return cleaned.strip()


def _pad(line: str, length: int) -> str:
    return (line + "<" * length)[:length]


def _clean(value: str) -> str:
    return value.replace("<", " ").strip()


def _split_names(segment: str) -> tuple[str, str]:
    surname, _, given = segment.partition("<<")
    return _clean(surname), " ".join(_clean(given).split())


def parse_td3(line1: str, line2: str, today: date) -> MrzData:
    l1, l2 = _pad(line1, 44), _pad(line2, 44)
    surname, given = _split_names(l1[5:44])
    composite = l2[0:10] + l2[13:20] + l2[21:43]
    return MrzData(
        format="TD3",
        document_type=_clean(l1[0:2]),
        issuing_country=_clean(l1[2:5]),
        document_number=_clean(l2[0:9]),
        surname=surname,
        given_names=given,
        nationality=_clean(l2[10:13]),
        birth_date=parse_mrz_date(l2[13:19], is_expiry=False, today=today),
        expiry_date=parse_mrz_date(l2[21:27], is_expiry=True, today=today),
        sex=_clean(l2[20]),
        checks={
            "document_number": verify(l2[0:9], l2[9]),
            "birth_date": verify(l2[13:19], l2[19]),
            "expiry_date": verify(l2[21:27], l2[27]),
            "optional_data": verify(l2[28:42], l2[42]),
            "composite": verify(composite, l2[43]),
        },
    )


def parse_td1(line1: str, line2: str, line3: str, today: date) -> MrzData:
    l1, l2, l3 = _pad(line1, 30), _pad(line2, 30), _pad(line3, 30)
    surname, given = _split_names(l3)
    composite = l1[5:30] + l2[0:7] + l2[8:15] + l2[18:29]
    return MrzData(
        format="TD1",
        document_type=_clean(l1[0:2]),
        issuing_country=_clean(l1[2:5]),
        document_number=_clean(l1[5:14]),
        surname=surname,
        given_names=given,
        nationality=_clean(l2[15:18]),
        birth_date=parse_mrz_date(l2[0:6], is_expiry=False, today=today),
        expiry_date=parse_mrz_date(l2[8:14], is_expiry=True, today=today),
        sex=_clean(l2[7]),
        checks={
            "document_number": verify(l1[5:14], l1[14]),
            "birth_date": verify(l2[0:6], l2[6]),
            "expiry_date": verify(l2[8:14], l2[14]),
            "composite": verify(composite, l2[29]),
        },
    )


def find_mrz(lines: list[str], today: date) -> MrzData | None:
    """Locate and parse an MRZ block among OCR lines (tolerates a few missing fillers)."""
    candidates = [normalize_mrz_line(t) for t in lines]
    candidates = [c for c in candidates if len(c) >= 14 and "<" in c and _MRZ_CHARS.match(c)]

    for i in range(len(candidates) - 1):
        a, b = candidates[i], candidates[i + 1]
        if 40 <= len(a) <= 44 and 40 <= len(b) <= 44 and a[0] == "P":
            return parse_td3(a, b, today)
    for i in range(len(candidates) - 2):
        a, b, c = candidates[i], candidates[i + 1], candidates[i + 2]
        # Line 1 is mostly '<' fillers which OCR engines frequently drop.
        if 15 <= len(a) <= 30 and 26 <= len(b) <= 30 and 14 <= len(c) <= 30 and a[0] in "IAC":
            return parse_td1(a, b, c, today)
    return None
