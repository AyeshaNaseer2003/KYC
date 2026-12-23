"""Integration tests: OCR-only verification, and adding the face match later.

The selfie is optional. Without one the document is read and checked as usual,
the face step is marked as skipped, and the case waits for a reviewer (identity
was not confirmed). A selfie can be added afterwards with
``POST /verifications/{id}/checks/face_match``; OCR is never re-run.
"""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.services.components import VisionComponents
from app.services.container import build_container
from tests.fakes import FakeCardDetector, FakeLiveness, fake_toolkit, make_image, png

API = "/api/v1"
GENUINE, OTHER = 7, 9


@pytest.fixture
def doc_client(settings, ocr, repository):
    components = VisionComponents(FakeCardDetector(), ocr, fake_toolkit(), liveness=FakeLiveness())
    container = build_container(settings, repository=repository, components=components)
    with TestClient(create_app(container=container)) as client:
        yield client


@pytest.fixture
def headers(doc_client) -> dict[str, str]:
    token = doc_client.post(f"{API}/auth/login", json={"username": "admin", "password": "admin123"})
    return {"Authorization": f"Bearer {token.json()['access_token']}"}


def submit_document_only(client, headers) -> dict:
    files = [("document", ("id.png", png(make_image(GENUINE)), "image/png"))]
    response = client.post(f"{API}/verifications", files=files, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def add_selfie(client, headers, vid, identity, *, expect=200) -> dict:
    files = [("selfie", ("selfie.png", png(make_image(identity, seed=1)), "image/png"))]
    response = client.post(f"{API}/verifications/{vid}/checks/face_match", files=files, headers=headers)
    assert response.status_code == expect, response.text
    return response.json()


def test_document_only_submission_reads_the_document_and_skips_the_face_match(doc_client, headers):
    record = submit_document_only(doc_client, headers)
    assert record["document"]["fields"]["full_name"] == "AYESHA KHAN"
    assert record["document"]["passed"] is True
    face = record["face_match"]
    assert face["selfie_provided"] is False and face["similarity"] is None
    assert face["document_face_found"] is True
    assert record["status"] == "manual_review"
    assert any("No face image provided" in r for r in record["decision"]["reasons"])
    assert "FACE_MISMATCH" not in {f["code"] for f in record["fraud"]["flags"]}
    assert "selfie" not in record["images"] and "document" in record["images"]


def test_document_only_progress_marks_the_face_step_skipped(doc_client):
    files = [("document", ("id.png", png(make_image(GENUINE)), "image/png"))]
    accepted = doc_client.post(f"{API}/verifications?wait=false", files=files).json()
    deadline = time.monotonic() + 10
    while True:
        view = doc_client.get(accepted["progress_url"], headers={"X-Progress-Token": accepted["progress_token"]})
        if view.json()["status"] != "processing" or time.monotonic() > deadline:
            break
        time.sleep(0.02)
    steps = {s["key"]: s for s in view.json()["steps"]}
    assert steps["document_agent"]["outcome"] == "passed"
    assert steps["face_match_agent"]["outcome"] == "skipped"
    assert view.json()["result"]["details"]["face_match"] == "not_provided"


def test_adding_a_matching_selfie_later_verifies_the_case_without_rereading_the_document(doc_client, headers):
    before = submit_document_only(doc_client, headers)
    after = add_selfie(doc_client, headers, before["id"], GENUINE)
    assert after["face_match"]["selfie_provided"] is True and after["face_match"]["matched"] is True
    assert after["status"] == "verified"
    assert after["document"] == before["document"]
    assert "selfie" in after["images"]
    agents = [t["agent"] for t in after["trace"]]
    assert agents.count("document_agent") == 1 and agents[-3:] == ["face_match_agent", "fraud_agent", "decision_agent"]


def test_a_selfie_of_someone_else_is_rejected(doc_client, headers):
    record = submit_document_only(doc_client, headers)
    after = add_selfie(doc_client, headers, record["id"], OTHER)
    assert after["face_match"]["matched"] is False
    assert "FACE_MISMATCH" in {f["code"] for f in after["fraud"]["flags"]}
    assert after["status"] == "rejected"


def test_liveness_without_a_selfie_compares_with_the_id_photo(doc_client, headers):
    record = submit_document_only(doc_client, headers)
    files = [("frames", ("f.png", png(make_image(GENUINE, seed=2)), "image/png"))]
    response = doc_client.post(f"{API}/verifications/{record['id']}/checks/liveness", files=files, headers=headers)
    liveness = response.json()["liveness"]
    assert liveness["same_person"] is True and "photo on the ID" in liveness["detail"]


def test_face_match_check_needs_a_selfie_and_a_trusted_caller(doc_client, headers):
    record = submit_document_only(doc_client, headers)
    url = f"{API}/verifications/{record['id']}/checks/face_match"
    assert doc_client.post(url, headers=headers).status_code == 422
    files = [("selfie", ("s.png", png(make_image(GENUINE, seed=1)), "image/png"))]
    assert doc_client.post(url, files=files).status_code == 401


def test_the_blocking_api_still_accepts_both_photos(doc_client, headers):
    files = [
        ("document", ("id.png", png(make_image(GENUINE)), "image/png")),
        ("selfie", ("selfie.png", png(make_image(GENUINE, seed=1)), "image/png")),
    ]
    record = doc_client.post(f"{API}/verifications", files=files, headers=headers).json()
    assert record["status"] == "verified" and record["face_match"]["selfie_provided"] is True
