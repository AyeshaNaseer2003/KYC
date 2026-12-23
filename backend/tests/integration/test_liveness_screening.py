"""Integration tests: the liveness and watchlist-screening agents inside the full pipeline (FR-15, FR-16).

Both checks may only *raise* suspicion: a spoofed selfie or a watchlist hit sends
the case to manual review, never to an automatic rejection, and neither result
is ever shown to the person who submitted.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.schemas.verification import ClientInfo, VerificationStatus
from app.services.components import VisionComponents
from app.services.container import build_container
from app.services.verification_service import Submission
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

GENUINE = 7

# A listed person whose name and date of birth match the document read by FakeOcr
# only when the test sets the OCR name to it.
LISTED = watchlist_entry("KHAN, Imran Listed", aliases=["I. L. KHAN"], birth_dates=["14 Aug 1994"], entry_id="ofac-42")
# Same name as the customer but a different date of birth: must not match.
NAMESAKE = watchlist_entry("KHAN, Ayesha", birth_dates=["1950"], entry_id="ofac-7")


@pytest.fixture
def screened_container(settings, ocr, repository):
    write_watchlist(settings.watchlist_dir, [LISTED, NAMESAKE])
    components = VisionComponents(
        card_detector=FakeCardDetector(), ocr=ocr, faces=fake_toolkit(), liveness=FakeLiveness()
    )
    return build_container(settings, repository=repository, components=components)


async def submit(container, *, spoof=False):
    return await container.verifications.submit(
        Submission(
            document=png(make_image(GENUINE)),
            selfie=png(make_image(GENUINE, seed=1, spoof=spoof)),
            client=ClientInfo(ip="203.0.113.10"),
        )
    )


def flag_codes(record) -> set[str]:
    return {f["code"] for f in record["fraud"]["flags"]}


@pytest.mark.anyio
async def test_genuine_user_passes_liveness_and_screening(screened_container):
    record = await submit(screened_container)
    assert record["status"] == VerificationStatus.VERIFIED, record["decision"]["reasons"]
    assert record["liveness"]["passed"] is True
    assert record["screening"]["status"] == "clear"  # the namesake is excluded by date of birth
    assert record["screening"]["lists"] == ["OFAC SDN (2026-12-01)"]


@pytest.mark.anyio
async def test_spoofed_selfie_goes_to_review_not_rejection(screened_container):
    record = await submit(screened_container, spoof=True)
    assert record["status"] == VerificationStatus.MANUAL_REVIEW
    assert record["liveness"]["passed"] is False
    assert "LIVENESS_FAILED" in flag_codes(record)
    assert any("printed picture or a screen" in r for r in record["decision"]["reasons"])


@pytest.mark.anyio
async def test_watchlist_hit_goes_to_review_with_the_entry(screened_container, ocr):
    ocr.lines = id_card_lines(name="IMRAN LISTED KHAN")
    record = await submit(screened_container)
    assert record["status"] == VerificationStatus.MANUAL_REVIEW
    assert record["screening"]["status"] == "potential_match"
    match = record["screening"]["matches"][0]
    assert match["entry_id"] == "ofac-42" and match["birth_date_match"] is True
    assert "SANCTIONS_MATCH" in flag_codes(record)


@pytest.mark.anyio
async def test_screening_that_cannot_run_is_not_skipped_silently(settings, ocr, repository):
    settings.screening_provider = "local"  # configured, but the watchlist file was never built
    components = VisionComponents(card_detector=FakeCardDetector(), ocr=ocr, faces=fake_toolkit())
    container = build_container(settings, repository=repository, components=components)
    record = await submit(container)
    assert record["status"] == VerificationStatus.MANUAL_REVIEW
    assert record["screening"]["status"] == "error"
    assert "Watchlist screening could not be completed" in record["decision"]["reasons"]


@pytest.mark.anyio
async def test_both_checks_are_optional(container):
    """Default test container: no liveness model, no watchlist - behaviour is unchanged."""
    record = await submit(container)
    assert record["status"] == VerificationStatus.VERIFIED
    assert record["liveness"]["available"] is False and record["liveness"]["passed"] is None
    assert record["screening"]["status"] == "not_screened"


def test_submitter_is_never_told_about_liveness_or_screening(screened_container, ocr):
    """No tipping-off: the submission response and public receipt carry neither result."""
    ocr.lines = id_card_lines(name="IMRAN LISTED KHAN")
    app = create_app(container=screened_container)
    with TestClient(app) as client:
        files = [
            ("document", ("id.png", png(make_image(GENUINE)), "image/png")),
            ("selfie", ("selfie.png", png(make_image(GENUINE, seed=1, spoof=True)), "image/png")),
        ]
        response = client.post("/api/v1/verifications", files=files)
        assert response.status_code == 201, response.text
        payload = response.json()
        payload["details"].pop("images")  # base64 data could contain any short word by chance
        body = json.dumps(payload).lower()
        for hidden in ("liveness", "screening", "sanction", "watchlist", "spoof", "ofac", "a screen"):
            assert hidden not in body, hidden
        receipt = client.get(f"/api/v1/verifications/{response.json()['id']}/receipt").text.lower()
        assert "screening" not in receipt and "liveness" not in receipt


def test_health_lists_the_new_components(client):
    components = client.get("/api/v1/health").json()["components"]
    assert components["liveness"]["available"] is False
    assert components["watchlist_screening"]["available"] is False
