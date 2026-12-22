"""Known national ID number formats.

Add a country by appending an :class:`IdFormat`. Patterns are matched against
the upper-cased number with surrounding whitespace removed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class IdFormat:
    name: str
    pattern: re.Pattern[str]
    # A pattern used to *find* the number anywhere in free OCR text.
    search: re.Pattern[str]


ID_FORMATS: tuple[IdFormat, ...] = (
    IdFormat(
        name="PK-CNIC",
        pattern=re.compile(r"^\d{5}-\d{7}-\d$"),
        search=re.compile(r"(?<!\d)\d{5}\s?-\s?\d{7}\s?-\s?\d(?!\d)"),
    ),
    IdFormat(
        name="IN-AADHAAR",
        pattern=re.compile(r"^\d{4}\s?\d{4}\s?\d{4}$"),
        search=re.compile(r"(?<!\d)\d{4}\s\d{4}\s\d{4}(?!\d)"),
    ),
    IdFormat(
        name="AE-EMIRATES-ID",
        pattern=re.compile(r"^784-?\d{4}-?\d{7}-?\d$"),
        search=re.compile(r"(?<!\d)784-?\d{4}-?\d{7}-?\d(?!\d)"),
    ),
)

GENERIC = re.compile(r"^[A-Z0-9][A-Z0-9\-]{4,18}[A-Z0-9]$")


def normalize_id(raw: str) -> str:
    value = raw.upper().strip()
    value = re.sub(r"\s*-\s*", "-", value)
    return value.strip(" .:;,")


def match_format(id_number: str) -> str | None:
    """Return the name of the national format this number matches, if any."""
    value = normalize_id(id_number)
    for fmt in ID_FORMATS:
        if fmt.pattern.match(value):
            return fmt.name
    return None


def is_plausible_id(id_number: str) -> bool:
    """Generic sanity check for formats we do not know specifically."""
    value = normalize_id(id_number).replace(" ", "")
    digits = sum(ch.isdigit() for ch in value)
    return bool(GENERIC.match(value)) and digits >= 4


def search_known_formats(text: str) -> tuple[str, str] | None:
    """Find a known-format ID number in free text. Returns (number, format)."""
    upper = text.upper()
    for fmt in ID_FORMATS:
        m = fmt.search.search(upper)
        if m:
            return normalize_id(re.sub(r"\s*-\s*", "-", m.group(0))), fmt.name
    return None
