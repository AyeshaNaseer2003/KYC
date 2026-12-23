"""Unit tests: watchlist parsing, name/date normalisation and matching (FR-16)."""

from __future__ import annotations

from datetime import date

import pytest

from app.agents.decision_policy import decide
from app.agents.fraud_agent import screening_flags
from app.schemas.verification import (
    DocumentResult,
    FaceMatchResult,
    FraudResult,
    ScreeningResult,
    VerificationStatus,
    WatchlistMatch,
)
from app.screening import build_screening_provider
from app.screening.names import compare_birth_date, normalize_name, parse_birth_date
from app.screening.opensanctions import OpenSanctionsProvider, category_for, parse_match_response
from app.screening.watchlist import LocalWatchlistProvider, WatchlistIndex, parse_ofac, parse_un
from tests.fakes import watchlist_entry, write_watchlist


# ------------------------------------------------------------ names ----
def test_normalize_name_folds_accents_and_punctuation():
    assert normalize_name("AL-ZAWAHIRI, Dr. Ayman") == "AL ZAWAHIRI DR AYMAN"
    assert normalize_name("Müller  Zoë") == "MULLER ZOE"
    assert normalize_name(None) == ""


@pytest.mark.parametrize(
    ("text", "start", "end"),
    [
        ("1948-12-10", date(1948, 12, 10), date(1948, 12, 10)),
        ("10 Dec 1948", date(1948, 12, 10), date(1948, 12, 10)),
        ("Dec 1948", date(1948, 12, 1), date(1948, 12, 31)),
        ("1960", date(1960, 1, 1), date(1960, 12, 31)),
        ("circa 1960", date(1959, 1, 1), date(1961, 12, 31)),
        ("1960 to 1962", date(1960, 1, 1), date(1962, 12, 31)),
        ("1959/1961", date(1959, 1, 1), date(1961, 12, 31)),
        ("01 Jan 1986 to 31 Dec 1987", date(1986, 1, 1), date(1987, 12, 31)),
    ],
)
def test_parse_birth_date_formats(text, start, end):
    parsed = parse_birth_date(text)
    assert parsed is not None and (parsed.start, parsed.end) == (start, end)


@pytest.mark.parametrize("text", ["", "unknown", "1990 to 1980", "31 Feb 1990", "1700"])
def test_parse_birth_date_rejects_garbage(text):
    assert parse_birth_date(text) is None


def test_compare_birth_date():
    assert compare_birth_date(date(1961, 5, 1), ["circa 1960"]) is True
    assert compare_birth_date(date(1970, 5, 1), ["circa 1960", "1965"]) is False
    assert compare_birth_date(None, ["1960"]) is None
    assert compare_birth_date(date(1970, 5, 1), []) is None


# ----------------------------------------------------------- sources ----
SDN_CSV = (
    '2674,"ABBAS, Abu","individual","SDGT",-0- ,-0- ,-0- ,-0- ,-0- ,-0- ,-0- ,'
    '"DOB 10 Dec 1948; alt. DOB circa 1950; POB Safed, Palestine."\n'
    '306,"BANCO NACIONAL DE CUBA",-0- ,"CUBA",-0- ,-0- ,-0- ,-0- ,-0- ,-0- ,-0- ,"a.k.a. \'BNC\'."\n'
    '7001,"DOE, John","individual","[SDGT] [IRAN]",-0- ,-0- ,-0- ,-0- ,-0- ,-0- ,-0- ,-0- \n'
    "\x1a\n"
)
ALT_CSV = '2674,12,"aka","ZAIDAN, Muhammad",-0- \n306,220,"aka","NATIONAL BANK OF CUBA",-0- \n'


def test_parse_ofac_keeps_individuals_with_aliases_and_birth_dates():
    entries = {e["id"]: e for e in parse_ofac(SDN_CSV, ALT_CSV)}
    assert set(entries) == {"ofac-2674", "ofac-7001"}  # the bank is not an individual
    abbas = entries["ofac-2674"]
    assert abbas["aliases"] == ["ZAIDAN, Muhammad"]
    assert abbas["birth_dates"] == ["10 Dec 1948", "circa 1950"]
    assert abbas["programs"] == ["SDGT"]
    assert entries["ofac-7001"]["programs"] == ["SDGT", "IRAN"]
    assert entries["ofac-7001"]["birth_dates"] == []


UN_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<CONSOLIDATED_LIST><INDIVIDUALS>
  <INDIVIDUAL>
    <DATAID>1</DATAID><FIRST_NAME>ERIC</FIRST_NAME><SECOND_NAME>BADEGE</SECOND_NAME>
    <UN_LIST_TYPE>DRC</UN_LIST_TYPE><REFERENCE_NUMBER>CDi.001</REFERENCE_NUMBER>
    <INDIVIDUAL_ALIAS><QUALITY>Good</QUALITY><ALIAS_NAME>Eric Badeggi</ALIAS_NAME></INDIVIDUAL_ALIAS>
    <INDIVIDUAL_ALIAS><QUALITY>Low</QUALITY><ALIAS_NAME>Eric</ALIAS_NAME></INDIVIDUAL_ALIAS>
    <INDIVIDUAL_DATE_OF_BIRTH><TYPE_OF_DATE>EXACT</TYPE_OF_DATE><YEAR>1971</YEAR></INDIVIDUAL_DATE_OF_BIRTH>
    <INDIVIDUAL_DATE_OF_BIRTH><TYPE_OF_DATE>EXACT</TYPE_OF_DATE><DATE>1972-03-04</DATE></INDIVIDUAL_DATE_OF_BIRTH>
    <INDIVIDUAL_DATE_OF_BIRTH><TYPE_OF_DATE>BETWEEN</TYPE_OF_DATE><FROM_YEAR>1969</FROM_YEAR><TO_YEAR>1970</TO_YEAR>
    </INDIVIDUAL_DATE_OF_BIRTH>
  </INDIVIDUAL>
</INDIVIDUALS><ENTITIES><ENTITY><FIRST_NAME>SOME COMPANY</FIRST_NAME></ENTITY></ENTITIES></CONSOLIDATED_LIST>
"""


def test_parse_un_keeps_individuals_and_good_aliases():
    [entry] = parse_un(UN_XML)
    assert entry["id"] == "un-CDi.001" and entry["name"] == "ERIC BADEGE"
    assert entry["aliases"] == ["Eric Badeggi"]
    assert entry["birth_dates"] == ["1971", "1972-03-04", "1969/1970"]
    assert entry["programs"] == ["DRC"]


# ---------------------------------------------------------- matching ----
@pytest.fixture
def index() -> WatchlistIndex:
    return WatchlistIndex(
        [
            watchlist_entry("SAMPLE, Alexander", birth_dates=["12 Mar 1975"], entry_id="ofac-1"),
            watchlist_entry("RAHMAN, Abdul Qadir Karim", birth_dates=["1968"], entry_id="ofac-2"),
            watchlist_entry("NOBIRTH, Petra", entry_id="ofac-3"),
            watchlist_entry("OMAR HUSSAIN", birth_dates=["1990"], entry_id="ofac-4"),
        ]
    )


def ids(matches) -> list[str]:
    return [m.entry_id for m in matches]


def test_exact_name_in_any_word_order_matches(index):
    matches = index.search("Alexander Sample", date(1975, 3, 12))
    assert ids(matches) == ["ofac-1"]
    assert matches[0].score == 1.0 and matches[0].birth_date_match is True


def test_ocr_merged_and_misread_names_match(index):
    assert ids(index.search("ALEXANDERSAMPLE", None)) == ["ofac-1"]
    assert ids(index.search("ALEXANDER SAMPIE", date(1975, 3, 12))) == ["ofac-1"]


def test_contradicting_birth_date_excludes_the_entry(index):
    assert index.search("Alexander Sample", date(1990, 1, 1)) == []


def test_unknown_birth_date_still_reports_the_name_match(index):
    [match] = index.search("Petra Nobirth", date(1990, 1, 1))
    assert match.birth_date_match is None


def test_partial_name_needs_a_confirming_birth_date(index):
    assert index.search("Abdul Rahman", None) == []
    assert index.search("Abdul Rahman", date(1980, 1, 1)) == []
    assert ids(index.search("Abdul Rahman", date(1968, 6, 1))) == ["ofac-2"]


def test_a_different_first_name_does_not_match(index):
    assert index.search("Mary Hussain", date(1990, 6, 1)) == []


def test_names_too_short_are_not_screened(index):
    assert index.search("Li", None) == []


def test_local_provider_reads_the_built_file(tmp_path):
    path = write_watchlist(tmp_path, [watchlist_entry("SAMPLE, Alexander")])
    provider = LocalWatchlistProvider(path)
    assert provider.available and provider.lists == ["OFAC SDN (2026-12-01)"]
    health = provider.health()
    assert health.available and "1 entries" in health.detail
    assert not LocalWatchlistProvider(tmp_path / "missing.json").health().available


def test_provider_selection(settings, tmp_path):
    assert build_screening_provider(settings) is None  # auto, no file -> off
    write_watchlist(settings.watchlist_dir, [watchlist_entry("SAMPLE, Alexander")])
    assert isinstance(build_screening_provider(settings), LocalWatchlistProvider)
    settings.screening_provider = "none"
    assert build_screening_provider(settings) is None
    settings.screening_provider = "opensanctions"
    provider = build_screening_provider(settings)
    assert isinstance(provider, OpenSanctionsProvider) and not provider.available  # no API key


# ------------------------------------------------------ OpenSanctions ----
def test_opensanctions_response_parsing():
    body = {
        "responses": {
            "q": {
                "results": [
                    {
                        "id": "Q123",
                        "caption": "Jane Minister",
                        "score": 0.93,
                        "match": True,
                        "datasets": ["peps"],
                        "properties": {"topics": ["role.pep"], "birthDate": ["1970-02-03"]},
                    },
                    {"id": "NK-1", "caption": "Weak", "score": 0.5, "match": False, "properties": {}},
                    {
                        "id": "NK-2",
                        "caption": "Wrong Birthday",
                        "score": 0.9,
                        "match": True,
                        "properties": {"topics": ["sanction"], "birthDate": ["1950"]},
                    },
                ]
            }
        }
    }
    [match] = parse_match_response(body, date(1970, 2, 3))
    assert match.entry_id == "Q123" and match.category == "pep" and match.birth_date_match is True
    assert match.url == "https://www.opensanctions.org/entities/Q123/"


def test_opensanctions_topic_categories():
    assert category_for(["sanction", "role.pep"]) == "sanctions"
    assert category_for(["role.rca"]) == "pep"
    assert category_for(["crime"]) == "watchlist"


# ------------------------------------------------- flags and policy ----
def match(category: str) -> WatchlistMatch:
    return WatchlistMatch(
        list_name="OFAC SDN", category=category, entry_id="x", listed_name="X", matched_name="X", score=0.95
    )


def test_screening_matches_become_high_severity_flags():
    result = ScreeningResult(status="potential_match", matches=[match("sanctions"), match("pep")])
    assert {f.code: f.severity.value for f in screening_flags(result)} == {
        "SANCTIONS_MATCH": "high",
        "PEP_MATCH": "high",
    }
    assert screening_flags(ScreeningResult(status="clear")) == []


def test_screening_error_sends_an_otherwise_clean_case_to_review():
    document = DocumentResult(available=True, passed=True, score=1.0)
    face = FaceMatchResult(available=True, similarity=0.8, matched=True, score=1.0)
    clean = decide(document, face, FraudResult())
    assert clean.status == VerificationStatus.VERIFIED
    failed = decide(document, face, FraudResult(), screening=ScreeningResult(status="error"))
    assert failed.status == VerificationStatus.MANUAL_REVIEW
    assert "Watchlist screening could not be completed" in failed.reasons
