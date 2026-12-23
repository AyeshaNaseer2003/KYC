"""Integration tests: the full LangGraph multi-agent pipeline with fake vision models.

Each scenario is a realistic attack or happy path (FR-01, FR-05, FR-06, FR-08 to FR-11).
"""

from __future__ import annotations

import pytest

from app.schemas.verification import ClientInfo, VerificationStatus
from app.services.verification_service import Submission
from tests.fakes import id_card_lines, make_image, png

pytestmark = pytest.mark.anyio

GENUINE = 7
IMPOSTOR = 9
NO_FACE = 0


async def submit(container, *, doc_identity=GENUINE, selfie_identity=GENUINE, ip="203.0.113.10"):
    return await container.verifications.submit(
        Submission(
            document=png(make_image(doc_identity)),
            selfie=png(make_image(selfie_identity, seed=1)),
            client=ClientInfo(ip=ip),
        )
    )


def flag_codes(record) -> set[str]:
    return {f["code"] for f in record["fraud"]["flags"]}


async def test_genuine_user_is_verified_by_all_six_agents(container):
    record = await submit(container)
    assert record["status"] == VerificationStatus.VERIFIED, record["decision"]["reasons"]
    assert record["decision"]["confidence"] >= 0.8
    agents = [t["agent"] for t in record["trace"]]
    assert agents == [
        "document_agent",
        "face_match_agent",
        "liveness_agent",
        "screening_agent",
        "fraud_agent",
        "decision_agent",
    ]
    assert all(t["status"] == "ok" for t in record["trace"])
    assert record["document"]["fields"]["id_number"] == "35202-1234567-1"
    assert record["face_match"]["matched"] is True
    assert set(record["images"]) == {"document", "document_face", "selfie"}


async def test_impostor_selfie_is_rejected(container):
    record = await submit(container, selfie_identity=IMPOSTOR)
    assert record["status"] == VerificationStatus.REJECTED
    assert "FACE_MISMATCH" in flag_codes(record)


async def test_selfie_without_a_face_goes_to_manual_review(container):
    record = await submit(container, selfie_identity=NO_FACE)
    assert record["status"] == VerificationStatus.MANUAL_REVIEW
    assert record["face_match"]["selfie_face_found"] is False
    assert record["face_match"]["matched"] is None


async def test_same_id_used_by_another_person_is_rejected(container):
    await submit(container)
    thief = await submit(container, doc_identity=IMPOSTOR, selfie_identity=IMPOSTOR)
    assert "DUPLICATE_ID_DIFFERENT_FACE" in flag_codes(thief)
    assert thief["status"] == VerificationStatus.REJECTED


async def test_returning_customer_is_verified_again(container):
    first = await submit(container)
    second = await submit(container)
    assert first["status"] == second["status"] == VerificationStatus.VERIFIED
    assert flag_codes(second) == set()


async def test_expired_document_is_rejected(container, ocr):
    ocr.lines = id_card_lines(issue="01.02.2011", expiry="01.02.2021")
    record = await submit(container)
    assert record["status"] == VerificationStatus.REJECTED
    assert any("expired" in r.lower() for r in record["decision"]["reasons"])


async def test_unreadable_document_goes_to_manual_review(container, ocr):
    ocr.lines = []
    record = await submit(container)
    assert record["status"] == VerificationStatus.MANUAL_REVIEW


async def test_document_without_portrait_cannot_be_auto_verified(container):
    record = await submit(container, doc_identity=NO_FACE)
    assert record["status"] != VerificationStatus.VERIFIED
    assert record["face_match"]["document_face_found"] is False


async def test_agent_crash_is_contained_and_routed_to_review(container, ocr):
    def explode(image):
        raise RuntimeError("OCR engine crashed")

    ocr.read = explode
    record = await submit(container)
    assert record["status"] == VerificationStatus.MANUAL_REVIEW
    doc_trace = next(t for t in record["trace"] if t["agent"] == "document_agent")
    assert doc_trace["status"] == "error"
