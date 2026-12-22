"""Decision Agent - classify the request and explain the decision.

1. Applies the deterministic :mod:`decision_policy` (verified / rejected /
   manual_review + confidence + reasons).
2. Produces a reviewer summary - from Claude when enabled, otherwise from a
   template - using only redacted data.
"""

from __future__ import annotations

import re
from typing import Any

from app.agents.base import AsyncAgent
from app.agents.decision_policy import DecisionPolicy, PolicyOutcome, decide
from app.agents.llm import DisabledNarrator, Narrator
from app.agents.state import VerificationState
from app.schemas.verification import (
    ComponentScores,
    DecisionResult,
    DocumentResult,
    FaceMatchResult,
    FraudResult,
    VerificationStatus,
)

STATUS_TEXT = {
    VerificationStatus.VERIFIED: "Verified automatically",
    VerificationStatus.REJECTED: "Rejected",
    VerificationStatus.MANUAL_REVIEW: "Sent to manual review",
}


def risk_level(outcome: PolicyOutcome, fraud: FraudResult) -> str:
    if outcome.status == VerificationStatus.REJECTED or fraud.risk_level == "high":
        return "high"
    if outcome.status == VerificationStatus.MANUAL_REVIEW or fraud.risk_level == "medium":
        return "medium"
    return "low"


def template_summary(outcome: PolicyOutcome) -> str:
    head = f"{STATUS_TEXT[outcome.status]} with {outcome.confidence:.0%} confidence."
    return head + " " + " ".join(f"{r}." if not r.endswith(".") else r for r in outcome.reasons[:4])


# Dates (ISO or numeric) and long digit runs such as ID numbers are masked before
# any text leaves the system. Check details and reasons are otherwise free text.
_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}[./-]\d{1,2}[./-]\d{2,4}\b")
_DIGITS = re.compile(r"\d[\d\- ]{4,}\d")


def mask_pii(text: str) -> str:
    return _DIGITS.sub("[number]", _DATE.sub("[date]", text))


def redacted_payload(
    outcome: PolicyOutcome,
    document: DocumentResult,
    face: FaceMatchResult,
    fraud: FraudResult,
) -> dict[str, Any]:
    """Only check outcomes and scores - no personal data."""

    def checks(result) -> list[dict[str, Any]]:
        return [{"code": c.code, "passed": c.passed, "detail": mask_pii(c.detail)} for c in result.checks]

    return {
        "decision": outcome.status.value,
        "confidence": outcome.confidence,
        "component_scores": outcome.scores.model_dump(),
        "reasons": [mask_pii(r) for r in outcome.reasons],
        "document": {"card_detected": document.card_detected, "checks": checks(document)},
        "face_match": {
            "available": face.available,
            "similarity": face.similarity,
            "threshold": face.threshold,
            "matched": face.matched,
        },
        "fraud_flags": [{"code": f.code, "severity": f.severity.value} for f in fraud.flags],
    }


class DecisionAgent(AsyncAgent):
    name = "decision_agent"

    def __init__(self, policy: DecisionPolicy, narrator: Narrator | None = None):
        self.policy = policy
        self.narrator = narrator or DisabledNarrator()

    async def run(self, state: VerificationState) -> dict[str, Any]:
        document = state.get("document") or DocumentResult()
        face = state.get("face_match") or FaceMatchResult()
        fraud = state.get("fraud") or FraudResult()
        outcome = decide(document, face, fraud, self.policy)

        summary, source = template_summary(outcome), "template"
        if self.narrator.enabled:
            payload = redacted_payload(outcome, document, face, fraud)
            llm_text = await self.narrator.summarize(payload)
            if llm_text:
                summary, source = llm_text, "llm"

        decision = DecisionResult(
            status=outcome.status,
            confidence=outcome.confidence,
            risk_level=risk_level(outcome, fraud),  # type: ignore[arg-type]
            component_scores=outcome.scores,
            reasons=outcome.reasons,
            summary=summary,
            summary_source=source,  # type: ignore[arg-type]
        )
        return {
            "decision": decision,
            "_summary": f"{outcome.status.value} (confidence {outcome.confidence:.2f}, summary via {source})",
        }

    def fallback(self, exc: Exception) -> dict[str, Any]:
        return {
            "decision": DecisionResult(
                status=VerificationStatus.MANUAL_REVIEW,
                confidence=0.0,
                risk_level="medium",
                component_scores=ComponentScores(),
                reasons=[f"Automated decision failed: {exc}"],
                summary="The automated decision could not be completed; please review manually.",
            ),
            "_summary": f"error: {exc}",
        }
