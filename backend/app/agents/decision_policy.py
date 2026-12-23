"""Deterministic, auditable decision policy.

The policy is a pure function so it can be unit-tested exhaustively and
explained to auditors: the same evidence always gives the same outcome.

Outcome precedence: ``rejected`` > ``manual_review`` > ``verified``.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.schemas.verification import (
    ComponentScores,
    DocumentResult,
    FaceMatchResult,
    FraudResult,
    ScreeningResult,
    Severity,
    VerificationStatus,
)


@dataclass(frozen=True)
class DecisionPolicy:
    verify_threshold: float = 0.80
    reject_threshold: float = 0.45
    w_document: float = 0.40
    w_face: float = 0.45
    w_fraud: float = 0.15


@dataclass
class PolicyOutcome:
    status: VerificationStatus
    confidence: float
    scores: ComponentScores
    reasons: list[str]


def _check(result, code: str):
    return next((c for c in result.checks if c.code == code), None)


def decide(
    document: DocumentResult,
    face: FaceMatchResult,
    fraud: FraudResult,
    policy: DecisionPolicy = DecisionPolicy(),
    screening: ScreeningResult | None = None,
) -> PolicyOutcome:
    scores = ComponentScores(
        document=round(document.score, 4),
        face_match=round(face.score, 4),
        fraud_risk=round(fraud.risk_score, 4),
    )
    # Without a selfie (OCR only) the face weight is left out, so the confidence
    # describes the document; such a case is never verified automatically.
    no_selfie = not face.selfie_provided
    w_face = 0.0 if no_selfie else policy.w_face
    total = policy.w_document + w_face + policy.w_fraud
    confidence = round(
        (policy.w_document * scores.document + w_face * scores.face_match + policy.w_fraud * (1.0 - scores.fraud_risk))
        / total,
        4,
    )

    reject: list[str] = []
    review: list[str] = []

    # ---- hard rejection rules ------------------------------------------
    expired = _check(document, "document_not_expired")
    if expired is not None and expired.passed is False:
        reject.append(f"Document expired ({expired.detail})")
    underage = _check(document, "age_eligible")
    if underage is not None and underage.passed is False:
        reject.append(f"Age requirement not met ({underage.detail})")
    for flag in fraud.flags:
        if flag.severity == Severity.CRITICAL:
            reject.append(f"Critical fraud signal: {flag.message}")
    # Low confidence only rejects when every piece of evidence was collected:
    # a missing model or an internal error must never count against the user.
    evidence_complete = document.available and face.available and face.similarity is not None
    if confidence < policy.reject_threshold:
        if evidence_complete:
            reject.append(f"Overall confidence {confidence:.0%} is below the rejection threshold")
        else:
            review.append("Insufficient evidence for an automatic decision")

    # ---- manual-review triggers ----------------------------------------
    if not document.available:
        review.append("Document analysis failed")
    elif not document.passed:
        failed = [f"{c.label}: no ({c.detail})" for c in document.checks if c.passed is False]
        review.append("Document checks failed - " + "; ".join(failed) if failed else "Document checks incomplete")
    if no_selfie:
        review.append("No face image provided: the holder's identity was not confirmed by a face match")
    elif not face.available:
        review.append("Face matching unavailable")
    elif face.matched is None:
        review.append(face.detail or "Faces could not be compared")
    elif face.matched is False:
        review.append(f"Face similarity below threshold ({face.detail})")
    for flag in fraud.flags:
        if flag.severity == Severity.HIGH:
            review.append(f"High-risk signal: {flag.message}")
    # A compliance check that was configured but could not run must not pass silently.
    if screening is not None and screening.status == "error":
        review.append("Watchlist screening could not be completed")
    if policy.reject_threshold <= confidence < policy.verify_threshold:
        review.append(f"Overall confidence {confidence:.0%} is below the auto-approval threshold")

    if reject:
        return PolicyOutcome(VerificationStatus.REJECTED, confidence, scores, reject + review)
    if review:
        return PolicyOutcome(VerificationStatus.MANUAL_REVIEW, confidence, scores, review)
    return PolicyOutcome(
        VerificationStatus.VERIFIED,
        confidence,
        scores,
        ["Document valid and the selfie matches the ID portrait"],
    )
