"""Integration tests: non-blocking submission with live per-step progress (FR-17)."""

from __future__ import annotations

import json
import time

from fastapi.testclient import TestClient

from app.main import create_app
from app.services.components import VisionComponents
from app.services.container import build_container
from app.services.verification_service import PROGRESS_STEPS, progress_entry, to_progress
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


def start(client, *, identity=7, selfie_identity=None, spoof=False):
    selfie_identity = identity if selfie_identity is None else selfie_identity
    files = [
        ("document", ("id.png", png(make_image(identity)), "image/png")),
        ("selfie", ("selfie.png", png(make_image(selfie_identity, seed=1, spoof=spoof)), "image/png")),
    ]
    return client.post(f"{API}/verifications?wait=false", files=files)


def poll(client, accepted, timeout=10.0) -> list[dict]:
    """Poll until finished; return every progress snapshot seen."""
    snapshots = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(accepted["progress_url"], headers={"X-Progress-Token": accepted["progress_token"]})
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        snapshots.append(response.json())
        if snapshots[-1]["status"] != "processing":
            return snapshots
        time.sleep(0.02)
    raise AssertionError("verification did not finish in time")


def test_submission_returns_at_once_and_reports_each_step(client):
    response = start(client)
    assert response.status_code == 202, response.text
    accepted = response.json()
    assert accepted["status"] == "processing" and accepted["progress_token"]

    final = poll(client, accepted)[-1]
    assert final["status"] == "verified" and final["percent"] == 100
    assert [s["key"] for s in final["steps"]] == [key for key, _ in PROGRESS_STEPS]
    assert all(s["state"] == "done" for s in final["steps"])
    steps = {s["key"]: s for s in final["steps"]}
    assert steps["document_agent"]["outcome"] == "passed"
    assert steps["face_match_agent"]["note"] == "Strong match"
    # The finished view carries the same receipt and details as the blocking API.
    result = final["result"]
    assert result["status"] == "verified" and result["details"]["fields"]["full_name"] == "AYESHA KHAN"


def test_progress_needs_the_submitters_token(client):
    accepted = start(client).json()
    poll(client, accepted)
    url = accepted["progress_url"]
    assert client.get(url).status_code == 404
    assert client.get(url, headers={"X-Progress-Token": "guess"}).status_code == 404
    # The token is never stored or returned in clear.
    public = client.get(f"{API}/verifications/{accepted['id']}/receipt").text
    assert accepted["progress_token"] not in public and "progress" not in public


def test_blocking_submission_is_unchanged(client):
    response = client.post(
        f"{API}/verifications",
        files=[
            ("document", ("id.png", png(make_image(7)), "image/png")),
            ("selfie", ("selfie.png", png(make_image(7, seed=1)), "image/png")),
        ],
    )
    assert response.status_code == 201 and response.json()["status"] == "verified"
    assert "progress_token" not in response.text


def test_liveness_and_screening_steps_never_reveal_their_outcome(settings, ocr, repository):
    write_watchlist(settings.watchlist_dir, [watchlist_entry("KHAN, Imran Listed", birth_dates=["14 Aug 1994"])])
    ocr.lines = id_card_lines(name="IMRAN LISTED KHAN")
    components = VisionComponents(FakeCardDetector(), ocr, fake_toolkit(), liveness=FakeLiveness())
    container = build_container(settings, repository=repository, components=components)
    with TestClient(create_app(container=container)) as client:
        accepted = start(client, spoof=True).json()
        snapshots = poll(client, accepted)
    final = snapshots[-1]
    assert final["status"] == "manual_review"
    steps = {s["key"]: s for s in final["steps"]}
    for key in ("liveness_agent", "screening_agent", "fraud_agent"):
        assert steps[key]["outcome"] == "completed" and steps[key]["note"] == ""
    payload = json.dumps([{k: v for k, v in s.items() if k != "result"} for s in snapshots]).lower()
    final_result = dict(final["result"])
    final_result["details"] = {k: v for k, v in final_result["details"].items() if k != "images"}
    payload += json.dumps(final_result).lower()
    for hidden in ("liveness", "sanction", "watchlist", "spoof", "ofac", "a screen"):
        assert hidden not in payload.replace("liveness_agent", ""), hidden


def test_progress_view_marks_the_next_step_running():
    record = {
        "_id": "v",
        "status": "processing",
        "progress": [{"agent": "document_agent", "outcome": "passed", "note": "12 checks passed"}],
    }
    view = to_progress(record)
    assert [s.state for s in view.steps] == ["done", "running", "pending", "pending", "pending", "pending"]
    assert view.percent == 17


def test_failed_document_names_only_the_public_reason():
    from app.schemas.verification import CheckResult, DocumentResult

    document = DocumentResult(
        checks=[
            CheckResult(code="document_not_expired", label="Not expired", passed=False),
            CheckResult(code="mrz_checksum", label="MRZ", passed=False, detail="field 3 wrong"),
        ]
    )
    entry = progress_entry("document_agent", {"document": document})
    assert entry == {"agent": "document_agent", "outcome": "failed", "note": "The document has expired"}
