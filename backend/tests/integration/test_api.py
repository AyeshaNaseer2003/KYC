"""Integration tests: HTTP API contract (docs/API.md)."""

from __future__ import annotations

import pytest

from app.core.config import Settings
from app.main import create_app
from app.services.container import build_container
from tests.fakes import make_image, png

API = "/api/v1"
NO_FACE = 0


def submit(client, *, identity=7, selfie_identity=None, headers=None, document=None, selfie=None):
    """POST /verifications with a document and one selfie (both PNG)."""
    selfie_identity = identity if selfie_identity is None else selfie_identity
    files = [
        ("document", ("id.png", document or png(make_image(identity)), "image/png")),
        ("selfie", ("selfie.png", selfie or png(make_image(selfie_identity, seed=1)), "image/png")),
    ]
    return client.post(f"{API}/verifications", files=files, headers=headers or {})


def needs_review(client):
    """A submission whose selfie shows no face, which the agents send to manual review."""
    return submit(client, selfie_identity=NO_FACE)


# ------------------------------------------------------------- system ----
def test_health_reports_components(client):
    body = client.get(f"{API}/health").json()
    assert body["status"] == "ok"
    assert set(body["components"]) >= {"card_detector", "ocr", "face_detector", "face_recognition"}


def test_login_success_and_failure(client):
    ok = client.post(f"{API}/auth/login", json={"username": "admin", "password": "admin123"})
    assert ok.status_code == 200 and ok.json()["token_type"] == "bearer"
    bad = client.post(f"{API}/auth/login", json={"username": "admin", "password": "nope"})
    assert bad.status_code == 401 and bad.json()["error"]["code"] == "invalid_credentials"


def test_me_endpoint(client, admin_headers):
    assert client.get(f"{API}/auth/me", headers=admin_headers).json() == {"username": "admin", "role": "admin"}


def test_admin_endpoints_require_authentication(client):
    for method, path in [("get", "/verifications"), ("get", "/stats"), ("get", "/auth/me")]:
        response = getattr(client, method)(f"{API}{path}")
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "unauthorized"


def test_api_key_cannot_use_admin_endpoints(client):
    response = client.get(f"{API}/verifications", headers={"X-API-Key": "test-key-123"})
    assert response.status_code == 403


def test_invalid_api_key_is_rejected(client):
    response = submit(client, headers={"X-API-Key": "bad"})
    assert response.status_code == 401 and response.json()["error"]["code"] == "invalid_api_key"


def test_production_refuses_default_secrets():
    """NFR-03: the dev defaults from .env.example must never reach production."""
    defaults = Settings(_env_file=None, environment="production", api_keys="demo-partner:sk_demo_change_me")
    with pytest.raises(RuntimeError, match="JWT_SECRET, ADMIN_PASSWORD, ID_HASH_SALT, API_KEYS"):
        create_app(settings=defaults)
    hardened = defaults.model_copy(
        update={
            "jwt_secret": "x" * 40,
            "admin_password": "a-long-unique-password",
            "id_hash_salt": "unique-salt-value",
            "api_keys": "bank:sk_live_random_value",
        }
    )
    assert create_app(settings=hardened).title.endswith("API")


# -------------------------------------------------------- submissions ----
def walk_keys(value) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in walk_keys(v)}
    if isinstance(value, list):
        return {k for v in value for k in walk_keys(v)}
    return set()


def test_anonymous_submission_returns_receipt_only(client, admin_headers):
    response = submit(client)
    assert response.status_code == 201, response.text
    assert response.headers["cache-control"] == "no-store"
    receipt = response.json()
    assert receipt["status"] == "verified"
    assert receipt["steps"] == {"document": "passed", "face_match": "passed"}
    assert "fraud" not in receipt and "document" not in receipt
    # No scores, thresholds or fraud signals anywhere, including inside `details`.
    hidden = {"similarity", "threshold", "confidence", "score", "weight", "fraud", "flags", "risk_score"}
    assert not walk_keys(receipt) & hidden

    detail = client.get(f"{API}/verifications/{receipt['id']}", headers=admin_headers).json()
    assert detail["decision"]["status"] == "verified"
    assert detail["document"]["fields"]["full_name"] == "AYESHA KHAN"
    assert "face_embedding" not in detail

    public = client.get(f"{API}/verifications/{receipt['id']}/receipt").json()
    assert public["status"] == "verified"
    assert public["details"] is None  # personal data only in the submission response


def test_submitter_sees_their_own_extracted_data(client):
    details = submit(client).json()["details"]
    assert details["fields"]["full_name"] == "AYESHA KHAN"
    assert details["fields"]["id_number"] == "35202-1234567-1"
    assert any("AYESHA KHAN" in line for line in details["ocr_text"])
    assert {c["code"] for c in details["checks"]} >= {"document_not_expired", "required_fields"}
    assert details["document_face_found"] and details["selfie_face_found"]
    assert details["face_match"] == "strong"
    assert set(details["images"]) == {"document", "document_face", "selfie"}
    assert all(url.startswith("data:image/jpeg;base64,") for url in details["images"].values())


def test_submitter_sees_a_coarse_face_result(client):
    assert submit(client, selfie_identity=8).json()["details"]["face_match"] == "no_match"
    no_face = needs_review(client).json()["details"]
    assert no_face["face_match"] == "not_compared"
    assert no_face["selfie_face_found"] is False
    assert "selfie" not in no_face["images"]


def test_api_key_client_gets_full_detail(client):
    headers = {"X-API-Key": "test-key-123"}
    body = submit(client, headers=headers).json()
    assert body["decision"]["status"] == "verified"
    assert body["client"]["channel"] == "api:acme-bank"
    # Internal fraud-matching data never leaves the server.
    assert not {"face_embedding", "portrait_embedding", "id_number_hash", "search_text"} & set(body)
    assert client.get(f"{API}/verifications/{body['id']}", headers=headers).status_code == 200


def test_anonymous_cannot_read_full_detail(client):
    vid = submit(client).json()["id"]
    assert client.get(f"{API}/verifications/{vid}").status_code == 401


def test_upload_validation(client):
    not_image = submit(client, document=b"%PDF-1.4 not an image")
    assert not_image.status_code == 422 and not_image.json()["error"]["code"] == "invalid_upload"

    tiny = submit(client, selfie=png(make_image(7, size=(60, 80))))
    assert tiny.status_code == 422 and tiny.json()["error"]["details"]["field"] == "selfie"

    no_document = client.post(f"{API}/verifications", files=[("selfie", ("s.png", png(make_image(7)), "image/png"))])
    assert no_document.status_code == 422 and no_document.json()["error"]["code"] == "validation_error"
    # The selfie is optional: the document alone is accepted (see test_document_only.py).
    no_selfie = client.post(f"{API}/verifications", files=[("document", ("id.png", png(make_image(7)), "image/png"))])
    assert no_selfie.status_code == 201


def test_selfie_without_a_face_needs_review(client):
    body = needs_review(client).json()
    assert body["status"] == "manual_review"
    assert body["steps"]["face_match"] == "review"


# -------------------------------------------------------------- admin ----
def test_manual_review_flow(client, admin_headers):
    vid = needs_review(client).json()["id"]
    response = client.post(
        f"{API}/verifications/{vid}/review",
        json={"decision": "verified", "notes": "Checked against bank records"},
        headers=admin_headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "verified"
    assert body["review"]["previous_status"] == "manual_review"
    assert body["review"]["reviewer"] == "admin"

    invalid = client.post(f"{API}/verifications/{vid}/review", json={"decision": "maybe"}, headers=admin_headers)
    assert invalid.status_code == 422


def test_list_filter_search_and_pagination(client, admin_headers):
    submit(client)
    needs_review(client)
    page = client.get(f"{API}/verifications", headers=admin_headers).json()
    assert page["total"] == 2 and len(page["items"]) == 2
    assert page["items"][0]["created_at"] >= page["items"][1]["created_at"]

    review = client.get(f"{API}/verifications?status=manual_review", headers=admin_headers).json()
    assert review["total"] == 1 and review["items"][0]["status"] == "manual_review"

    found = client.get(f"{API}/verifications?q=ayesha", headers=admin_headers).json()
    assert found["total"] == 2
    assert client.get(f"{API}/verifications?q=nobody", headers=admin_headers).json()["total"] == 0

    paged = client.get(f"{API}/verifications?page=2&page_size=1", headers=admin_headers).json()
    assert len(paged["items"]) == 1 and paged["page"] == 2


def test_images_are_served_to_admins_only(client, admin_headers):
    detail = client.get(f"{API}/verifications/{submit(client).json()['id']}", headers=admin_headers).json()
    url = detail["images"]["selfie"]
    image = client.get(url, headers=admin_headers)
    assert image.status_code == 200 and image.headers["content-type"] == "image/jpeg"
    assert image.content[:2] == b"\xff\xd8"
    assert client.get(url).status_code == 401
    assert client.get(url.replace("selfie", "passport"), headers=admin_headers).status_code == 422


def test_delete_erases_record_and_images(client, admin_headers, container):
    vid = submit(client).json()["id"]
    assert client.delete(f"{API}/verifications/{vid}", headers=admin_headers).status_code == 204
    assert client.get(f"{API}/verifications/{vid}", headers=admin_headers).status_code == 404
    assert not (container.settings.storage_dir / vid).exists()
    assert client.delete(f"{API}/verifications/{vid}", headers=admin_headers).status_code == 404


def test_unknown_or_malformed_ids(client, admin_headers):
    assert (
        client.get(f"{API}/verifications/00000000-0000-0000-0000-000000000000", headers=admin_headers).status_code
        == 404
    )
    assert client.get(f"{API}/verifications/not-a-uuid", headers=admin_headers).status_code == 422


def test_stats(client, admin_headers):
    submit(client)
    needs_review(client)
    stats = client.get(f"{API}/stats?days=7", headers=admin_headers).json()
    assert stats["total"] == 2
    assert stats["by_status"]["verified"] == 1 and stats["pending_review"] == 1
    assert len(stats["daily"]) == 7


# -------------------------------------------------- security settings ----
def test_rate_limit(settings, ocr, repository):
    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.services.components import VisionComponents
    from tests.fakes import FakeCardDetector, fake_toolkit

    settings.rate_limit_per_minute = 2
    components = VisionComponents(FakeCardDetector(), ocr, fake_toolkit())
    container = build_container(settings, repository=repository, components=components)
    with TestClient(create_app(container=container)) as limited:
        responses = [submit(limited) for _ in range(3)]
    assert [r.status_code for r in responses] == [201, 201, 429]
    error = responses[-1].json()["error"]
    assert error["code"] == "rate_limited" and error["details"]["retry_after_seconds"] >= 1


def test_require_api_key_mode(client, container):
    container.settings.require_api_key = True
    response = submit(client)
    assert response.status_code == 401 and response.json()["error"]["code"] == "api_key_required"
    assert submit(client, headers={"X-API-Key": "test-key-123"}).status_code == 201
