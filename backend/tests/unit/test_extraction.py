"""Unit tests: dates, MRZ, ID formats and field extraction (FR-03, FR-04)."""

from __future__ import annotations

from datetime import date

import pytest

from app.extraction.dates import age_on, find_dates, parse_mrz_date
from app.extraction.fields import extract_fields
from app.extraction.id_formats import match_format, search_known_formats
from app.extraction.mrz import check_digit, find_mrz, parse_td1, parse_td3
from app.vision.ocr import OcrLine
from tests.fakes import id_card_lines

TODAY = date(2026, 12, 22)

# ICAO Doc 9303 specimen MRZs (valid check digits).
TD3 = (
    "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<",
    "L898902C36UTO7408122F1204159ZE184226B<<<<<10",
)
TD1 = (
    "I<UTOD231458907<<<<<<<<<<<<<<<",
    "7408122F1204159UTO<<<<<<<<<<<6",
    "ERIKSSON<<ANNA<MARIA<<<<<<<<<<",
)


def lines(*texts: str) -> list[OcrLine]:
    return [OcrLine(t, 0.9, (0.0, 20.0 * i, 100.0, 18.0)) for i, t in enumerate(texts)]


# ---------------------------------------------------------------- dates ----
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("14.08.1994", date(1994, 8, 14)),
        ("14/08/1994", date(1994, 8, 14)),
        ("1994-08-14", date(1994, 8, 14)),
        ("14 AUG 1994", date(1994, 8, 14)),
        ("14AUG1994", date(1994, 8, 14)),
        ("Aug 14, 1994", date(1994, 8, 14)),
        ("08/25/1994", date(1994, 8, 25)),  # month-first is detected when day > 12
    ],
)
def test_find_dates_supports_common_formats(text, expected):
    assert find_dates(text)[0].value == expected


def test_find_dates_ignores_invalid_and_id_numbers():
    assert find_dates("31.02.2020") == []
    assert find_dates("35202-1234567-1") == []


def test_mrz_dates_use_sliding_century():
    assert parse_mrz_date("740812", is_expiry=False, today=TODAY) == date(1974, 8, 12)
    assert parse_mrz_date("050101", is_expiry=False, today=TODAY) == date(2005, 1, 1)
    assert parse_mrz_date("310101", is_expiry=True, today=TODAY) == date(2031, 1, 1)


def test_age_on_handles_birthday_not_yet_reached():
    assert age_on(date(2000, 12, 23), TODAY) == 25
    assert age_on(date(2000, 12, 22), TODAY) == 26


# ------------------------------------------------------------------ MRZ ----
def test_check_digit_matches_icao_examples():
    assert check_digit("L898902C3") == 6
    assert check_digit("740812") == 2
    assert check_digit("120415") == 9


def test_parse_td3_specimen_is_valid():
    mrz = parse_td3(*TD3, today=TODAY)
    assert mrz.valid
    assert mrz.document_number == "L898902C3"
    assert mrz.surname == "ERIKSSON" and mrz.given_names == "ANNA MARIA"
    assert mrz.birth_date == date(1974, 8, 12)
    assert mrz.sex == "F"


def test_parse_td1_specimen_is_valid():
    mrz = parse_td1(*TD1, today=TODAY)
    assert mrz.valid, mrz.checks
    assert mrz.document_number == "D23145890"
    assert mrz.full_name == "ANNA MARIA ERIKSSON"


def test_tampered_mrz_breaks_checksum():
    tampered = TD3[1].replace("7408122", "7508122")  # birth year edited, check digit kept
    mrz = parse_td3(TD3[0], tampered, today=TODAY)
    assert not mrz.valid
    assert mrz.checks["birth_date"] is False


def test_find_mrz_tolerates_spaces_and_missing_fillers():
    noisy = ["REPUBLIC OF UTOPIA", TD3[0].replace("<", " <", 1)[:-3], TD3[1]]
    mrz = find_mrz(noisy, TODAY)
    assert mrz is not None and mrz.format == "TD3" and mrz.valid


# ----------------------------------------------------------- ID formats ----
def test_known_id_formats():
    assert match_format("35202-1234567-1") == "PK-CNIC"
    assert match_format("784-1990-1234567-1") == "AE-EMIRATES-ID"
    assert search_known_formats("CNIC 35202 - 1234567 - 1 issued")[0] == "35202-1234567-1"


# --------------------------------------------------------------- fields ----
def test_extracts_cnic_layout_with_labels_above_values():
    result = extract_fields(lines(*id_card_lines()), TODAY)
    f = result.fields
    assert f.full_name == "AYESHA KHAN"
    assert f.id_number == "35202-1234567-1"
    assert f.date_of_birth == date(1994, 8, 14)
    assert f.issue_date == date(2021, 2, 1)
    assert f.expiry_date == date(2031, 2, 1)
    assert f.sex == "F"
    assert f.document_type == "national_id"
    assert result.id_format == "PK-CNIC"


def test_father_name_is_never_used_as_holder_name():
    result = extract_fields(lines("Father Name", "IMRAN KHAN", "Name: SARA AHMED"), TODAY)
    assert result.fields.full_name == "SARA AHMED"


def test_extracts_inline_labels_and_surname_given_names():
    result = extract_fields(
        lines(
            "Surname: DOE",
            "Given Names: JOHN PAUL",
            "Document No: X1234567",
            "Date of Birth: 01 JAN 1990",
            "Date of Expiry: 01/01/2030",
            "Nationality: CANADIAN",
        ),
        TODAY,
    )
    f = result.fields
    assert f.full_name == "JOHN PAUL DOE"
    assert f.id_number == "X1234567"
    assert f.date_of_birth == date(1990, 1, 1)
    assert f.expiry_date == date(2030, 1, 1)
    assert f.nationality == "CANADIAN"


def test_mrz_fills_missing_fields_and_cross_checks_printed_text():
    result = extract_fields(lines("PASSPORT", "Surname ERIKSSON", "Given names ANNA MARIA", *TD3), TODAY)
    assert result.mrz is not None and result.mrz.valid
    assert result.fields.id_number == "L898902C3"
    assert result.fields.date_of_birth == date(1974, 8, 12)
    assert result.fields.document_type == "passport"
    assert result.mrz_consistency == {"full_name": True}


def test_mrz_mismatch_with_printed_text_is_detected():
    result = extract_fields(lines("Date of Birth 12.08.1980", *TD3), TODAY)
    assert result.mrz_consistency["date_of_birth"] is False


def test_real_ocr_quirks_dropped_spaces_glued_dates_truncated_mrz():
    """Regression: output captured from RapidOCR on a generated specimen card."""
    result = extract_fields(
        lines(
            "NATIONALIDENTITYCARD",
            "Name",
            "ALEXSAMPLE",
            "FatherName",
            "JAMESSAMPLE",
            "IdentityNumber",
            "12345-6789012-3",
            "Dateof Birth",
            "14.081994",
            "IDDML1234567897<<",  # OCR dropped the trailing fillers
            "9408148M3212208DML<<<<<<<<<<<8",
            "SAMPLE<<ALEX<<<<<<<<<<<<<<<<<<",
        ),
        TODAY,
    )
    assert result.mrz is not None and result.mrz.valid, result.mrz and result.mrz.checks
    assert result.mrz_consistency == {"id_number": True, "date_of_birth": True, "full_name": True}
    assert result.fields.full_name == "ALEX SAMPLE"  # spacing restored from the MRZ
    assert result.fields.date_of_birth == date(1994, 8, 14)


def test_two_column_dates_are_matched_by_position():
    """Regression: 'Date of Issue' and 'Date of Expiry' as separate OCR boxes on one row."""
    boxes = [
        OcrLine("Date of Issue", 0.9, (40.0, 440.0, 150.0, 20.0)),
        OcrLine("Date of Expiry", 0.9, (310.0, 440.0, 160.0, 20.0)),
        OcrLine("23.12.2022", 0.9, (40.0, 470.0, 170.0, 26.0)),
        OcrLine("20.12.2032", 0.9, (310.0, 470.0, 170.0, 26.0)),
    ]
    fields = extract_fields(boxes, TODAY).fields
    assert fields.issue_date == date(2022, 12, 23)
    assert fields.expiry_date == date(2032, 12, 20)


def test_value_to_the_right_of_a_label_box():
    boxes = [OcrLine("Name:", 0.9, (10.0, 10.0, 60.0, 20.0)), OcrLine("SARA AHMED", 0.9, (90.0, 10.0, 150.0, 20.0))]
    assert extract_fields(boxes, TODAY).fields.full_name == "SARA AHMED"


def test_unlabelled_dates_never_create_a_past_expiry():
    result = extract_fields(lines("JOHN DOE", "01.01.1990", "05.05.2015"), TODAY)
    assert result.fields.date_of_birth == date(1990, 1, 1)
    assert result.fields.expiry_date is None
