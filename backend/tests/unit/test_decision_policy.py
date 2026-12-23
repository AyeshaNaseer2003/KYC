"""Unit tests: decision policy (FR-09)."""

from __future__ import annotations

from app.agents.decision_agent import template_summary
from app.agents.decision_policy import DecisionPolicy, decide
from app.schemas.verification import (
    CheckResult,
    DocumentResult,
    FaceMatchResult,
    FraudFlag,
    FraudResult,
    Severity,
    VerificationStatus,
)


def good_document(**overrides) -> DocumentResult:
    data = dict(
        card_detected=True,
        score=0.95,
        passed=True,
        checks=[CheckResult(code="document_not_expired", label="Not expired", passed=True)],
    )
    data.update(overrides)
    return DocumentResult(**data)


def good_face(**overrides) -> FaceMatchResult:
    data = dict(
        available=True,
        model="arcface",
        similarity=0.62,
        threshold=0.35,
        matched=True,
        score=1.0,
        document_face_found=True,
        selfie_face_found=True,
    )
    data.update(overrides)
    return FaceMatchResult(**data)


def test_all_green_is_verified():
    outcome = decide(good_document(), good_face(), FraudResult())
    assert outcome.status == VerificationStatus.VERIFIED
    assert outcome.confidence >= 0.8


def test_expired_document_is_rejected():
    doc = good_document(
        passed=False,
        checks=[
            CheckResult(code="document_not_expired", label="Not expired", passed=False, detail="expired 2020-01-01")
        ],
    )
    outcome = decide(doc, good_face(), FraudResult())
    assert outcome.status == VerificationStatus.REJECTED
    assert any("expired" in r.lower() for r in outcome.reasons)


def test_critical_fraud_flag_is_rejected():
    fraud = FraudResult(
        flags=[FraudFlag(code="FACE_MISMATCH", severity=Severity.CRITICAL, message="mismatch")],
        risk_score=0.9,
        risk_level="high",
    )
    outcome = decide(good_document(), good_face(), fraud)
    assert outcome.status == VerificationStatus.REJECTED


def test_high_fraud_flag_goes_to_manual_review():
    fraud = FraudResult(
        flags=[FraudFlag(code="MRZ_TEXT_MISMATCH", severity=Severity.HIGH, message="m")],
        risk_score=0.6,
        risk_level="medium",
    )
    outcome = decide(good_document(), good_face(), fraud)
    assert outcome.status == VerificationStatus.MANUAL_REVIEW


def test_missing_face_model_goes_to_manual_review():
    outcome = decide(good_document(), FaceMatchResult(available=False), FraudResult())
    assert outcome.status == VerificationStatus.MANUAL_REVIEW
    assert "Face matching unavailable" in outcome.reasons


def test_weak_face_match_goes_to_manual_review():
    outcome = decide(good_document(), good_face(similarity=0.25, matched=False, score=0.35), FraudResult())
    assert outcome.status == VerificationStatus.MANUAL_REVIEW


def failed_quality_document() -> DocumentResult:
    check = CheckResult(code="image_quality", label="Image is sharp and well lit", passed=False, detail="blurry")
    return good_document(passed=False, checks=[check])


def test_failed_document_checks_go_to_manual_review():
    outcome = decide(failed_quality_document(), good_face(), FraudResult())
    assert outcome.status == VerificationStatus.MANUAL_REVIEW
    assert "Document checks failed - Image is sharp and well lit: no (blurry)" in outcome.reasons


def test_very_low_confidence_is_rejected():
    weak_face = good_face(similarity=0.16, matched=False, score=0.03)
    outcome = decide(DocumentResult(score=0.1), weak_face, FraudResult())
    assert outcome.status == VerificationStatus.REJECTED


def test_low_confidence_with_missing_evidence_goes_to_review_not_rejection():
    outcome = decide(DocumentResult(available=False), FaceMatchResult(available=True), FraudResult())
    assert outcome.status == VerificationStatus.MANUAL_REVIEW
    assert "Insufficient evidence for an automatic decision" in outcome.reasons


def test_rejection_takes_precedence_and_keeps_review_reasons():
    fraud = FraudResult(
        flags=[FraudFlag(code="DUPLICATE_ID_DIFFERENT_FACE", severity=Severity.CRITICAL, message="stolen ID")],
        risk_score=0.9,
        risk_level="high",
    )
    outcome = decide(failed_quality_document(), good_face(), fraud)
    assert outcome.status == VerificationStatus.REJECTED
    assert any("Document checks failed" in r for r in outcome.reasons)


def test_thresholds_are_configurable():
    strict = DecisionPolicy(verify_threshold=0.99)
    outcome = decide(good_document(), good_face(), FraudResult(), strict)
    assert outcome.status == VerificationStatus.MANUAL_REVIEW


def test_summary_states_the_outcome_confidence_and_reasons():
    """FR-09 AC6: the reviewer summary is built from the outcome and its reasons."""
    expired = [CheckResult(code="document_not_expired", label="Not expired", passed=False, detail="expired 2020-01-31")]
    outcome = decide(good_document(checks=expired), good_face(), FraudResult())
    summary = template_summary(outcome)
    assert summary.startswith(f"Rejected with {outcome.confidence:.0%} confidence.")
    assert outcome.reasons[0] in summary


def no_selfie_face() -> FaceMatchResult:
    return FaceMatchResult(available=True, model="arcface", document_face_found=True, selfie_provided=False)


def test_document_only_case_is_never_verified_automatically():
    outcome = decide(good_document(), no_selfie_face(), FraudResult(risk_score=0.0))
    assert outcome.status == VerificationStatus.MANUAL_REVIEW
    assert any("No face image provided" in r for r in outcome.reasons)
    assert not any("Face matching unavailable" in r for r in outcome.reasons)


def test_document_only_confidence_leaves_the_face_weight_out():
    policy = DecisionPolicy()
    outcome = decide(good_document(score=0.9), no_selfie_face(), FraudResult(risk_score=0.0), policy)
    expected = (policy.w_document * 0.9 + policy.w_fraud * 1.0) / (policy.w_document + policy.w_fraud)
    assert abs(outcome.confidence - round(expected, 4)) < 1e-9


def test_document_only_case_is_still_rejected_by_hard_rules():
    expired = good_document(
        passed=False, checks=[CheckResult(code="document_not_expired", label="Not expired", passed=False)]
    )
    outcome = decide(expired, no_selfie_face(), FraudResult(risk_score=0.0))
    assert outcome.status == VerificationStatus.REJECTED
