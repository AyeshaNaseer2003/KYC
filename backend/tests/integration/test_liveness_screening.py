"""Integration tests: the optional liveness and sanctions checks (FR-15, FR-16).

Both run on request, after the main verification, through
``POST /verifications/{id}/checks/liveness`` and ``.../checks/screening``.
They never re-run OCR or the face match, and they may only *raise* suspicion:
a spoof or a watchlist hit sends the case to manual review, never to an
automatic rejection - except a confidently different person at the camera.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.services.components import VisionComponents
from app.services.container import build_container
from tests.fakes import (
    FakeCardDetector,
    FakeLiveness,
    fake_toolkit,
    id_card_lines,
    make_image,
    png,
    watchlist_entry,
    write_watchlist,
)

API = "/api/v1"
GENUINE, OTHER = 7, 9

LISTED = watchlist_entry("KHAN, Imran Listed", aliases=["I. L. KHAN"], birth_dates=["14 Aug 1994"], entry_id="ofac-42")
# Same name as the customer but a different date of birth: must not match.
NAMESAKE = watchlist_entry("KHAN, Ayesha", birth_dates=["1950"], entry_id="ofac-7")


@pytest.fixture
def checks_client(settings, ocr, repository):
    write_watchlist(settings.watchlist_dir, [LISTED, NAMESAKE])
    components = VisionComponents(FakeCardDetector(), ocr, fake_toolkit(), liveness=FakeLiveness())
    container = build_container(settings, repository=repository, components=components)
    with TestClient(create_app(container=container)) as client:
        yield client


@pytest.fixture
def headers(checks_client) -> dict[str, str]:
    token = checks_client.post(f"{API}/auth/login", json={"username": "admin", "password": "admin123"})
    return {"Authorization": f"Bearer {token.json()['access_token']}"}


def submit(client, headers) -> dict:
    files = [
        ("document", ("id.png", png(make_image(GENUINE)), "image/png")),
        ("selfie", ("selfie.png", png(make_image(GENUINE, seed=1)), "image/png")),
    ]
    response = client.post(f"{API}/verifications", files=files, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def liveness(client, headers, vid, *frames) -> dict:
    files = [("frames", (f"frame{i}.png", png(frame), "image/png")) for i, frame in enumerate(frames)]
    response = client.post(f"{API}/verifications/{vid}/checks/liveness", files=files, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def screening(client, headers, vid) -> dict:
    response = client.post(f"{API}/verifications/{vid}/checks/screening", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def flag_codes(record) -> set[str]:
    return {f["code"] for f in record["fraud"]["flags"]}


def test_main_verification_does_not_run_the_optional_checks(checks_client, headers):
    record = submit(checks_client, headers)
    assert record["status"] == "verified"
    assert record["liveness"] is None and record["screening"] is None
    agents = [t["agent"] for t in record["trace"]]
    assert agents == ["document_agent", "face_match_agent", "fraud_agent", "decision_agent"]


def test_passing_checks_keep_the_case_verified_and_leave_ocr_and_face_match_untouched(checks_client, headers):
    before = submit(checks_client, headers)
    liveness(checks_client, headers, before["id"], make_image(GENUINE, seed=2), make_image(GENUINE, seed=3))
    after = screening(checks_client, headers, before["id"])
    assert after["status"] == "verified"
    assert after["liveness"]["passed"] is True and after["liveness"]["same_person"] is True
    assert after["screening"]["status"] == "clear"  # the namesake is excluded by date of birth
    assert after["screening"]["lists"] == ["OFAC SDN (2026-12-01)"]
    assert after["document"] == before["document"] and after["face_match"] == before["face_match"]
    agents = [t["agent"] for t in after["trace"]]
    assert agents[:4] == ["document_agent", "face_match_agent", "fraud_agent", "decision_agent"]
    assert "liveness_agent" in agents and "screening_agent" in agents


def test_spoofed_capture_goes_to_review_not_rejection(checks_client, headers):
    record = submit(checks_client, headers)
    after = liveness(checks_client, headers, record["id"], make_image(GENUINE, spoof=True))
    assert after["status"] == "manual_review"
    assert after["liveness"]["passed"] is False
    assert "LIVENESS_FAILED" in flag_codes(after)


def test_a_different_person_at_the_camera_is_rejected(checks_client, headers):
    record = submit(checks_client, headers)
    after = liveness(checks_client, headers, record["id"], make_image(OTHER))
    assert after["liveness"]["same_person"] is False
    assert "LIVENESS_DIFFERENT_PERSON" in flag_codes(after)
    assert after["status"] == "rejected"


def test_watchlist_hit_goes_to_review_with_the_entry(checks_client, headers, ocr):
    ocr.lines = id_card_lines(name="IMRAN LISTED KHAN")
    record = submit(checks_client, headers)
    assert record["status"] == "verified"  # the main verification knows nothing of the lists
    after = screening(checks_client, headers, record["id"])
    assert after["status"] == "manual_review"
    assert after["screening"]["status"] == "potential_match"
    match = after["screening"]["matches"][0]
    assert match["entry_id"] == "ofac-42" and match["birth_date_match"] is True
    assert "SANCTIONS_MATCH" in flag_codes(after)


def test_the_applicant_receipt_never_reveals_a_watchlist_hit(checks_client, headers, ocr):
    """No tipping-off: the public receipt shows the status only, never the screening."""
    ocr.lines = id_card_lines(name="IMRAN LISTED KHAN")
    record = submit(checks_client, headers)
    screening(checks_client, headers, record["id"])
    receipt = checks_client.get(f"{API}/verifications/{record['id']}/receipt")
    assert receipt.status_code == 200
    text = receipt.text.lower()
    assert receipt.json()["status"] == "manual_review"
    for word in ("sanction", "watchlist", "ofac", "screening", "liveness"):
        assert word not in text


def test_one_checks_flags_survive_running_the_other(checks_client, headers):
    record = submit(checks_client, headers)
    liveness(checks_client, headers, record["id"], make_image(GENUINE, spoof=True))
    after = screening(checks_client, headers, record["id"])
    assert "LIVENESS_FAILED" in flag_codes(after) and after["status"] == "manual_review"


def test_checks_need_a_trusted_caller_and_a_finished_unreviewed_case(checks_client, headers):
    record = submit(checks_client, headers)
    url = f"{API}/verifications/{record['id']}/checks/screening"
    assert checks_client.post(url).status_code == 401  # anonymous
    assert checks_client.post(url, headers={"X-API-Key": "test-key-123"}).status_code == 200
    checks_client.post(
        f"{API}/verifications/{record['id']}/review", json={"decision": "verified", "notes": "ok"}, headers=headers
    )
    response = checks_client.post(url, headers=headers)
    assert response.status_code == 409 and "reviewed" in response.json()["error"]["message"]


def test_liveness_needs_frames(checks_client, headers):
    record = submit(checks_client, headers)
    response = checks_client.post(f"{API}/verifications/{record['id']}/checks/liveness", headers=headers)
    assert response.status_code == 422


def test_unavailable_checks_are_refused_clearly(client, admin_headers):
    """Default test container: no liveness model and no watchlist."""
    files = [
        ("document", ("id.png", png(make_image(GENUINE)), "image/png")),
        ("selfie", ("selfie.png", png(make_image(GENUINE, seed=1)), "image/png")),
    ]
    vid = client.post(f"{API}/verifications", files=files, headers=admin_headers).json()["id"]
    response = client.post(f"{API}/verifications/{vid}/checks/screening", headers=admin_headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "check_unavailable"
    frames = [("frames", ("f.png", png(make_image(GENUINE)), "image/png"))]
    response = client.post(f"{API}/verifications/{vid}/checks/liveness", files=frames, headers=admin_headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "check_unavailable"


def test_health_lists_the_optional_components(client):
    components = client.get(f"{API}/health").json()["components"]
    assert components["liveness"]["available"] is False
    assert components["watchlist_screening"]["available"] is False
