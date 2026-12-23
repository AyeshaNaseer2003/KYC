"""Decision Agent - classify the request and explain the decision.

1. Applies the deterministic :mod:`decision_policy` (verified / rejected /
   manual_review + confidence + reasons).
2. Writes a short summary of the outcome for human reviewers.
"""

from __future__ import annotations

from typing import Any

from app.agents.base import AsyncAgent
from app.agents.decision_policy import DecisionPolicy, PolicyOutcome, decide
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


class DecisionAgent(AsyncAgent):
    name = "decision_agent"

    def __init__(self, policy: DecisionPolicy):
        self.policy = policy

    async def run(self, state: VerificationState) -> dict[str, Any]:
        document = state.get("document") or DocumentResult()
        face = state.get("face_match") or FaceMatchResult()
        fraud = state.get("fraud") or FraudResult()
        outcome = decide(document, face, fraud, self.policy, screening=state.get("screening"))

        decision = DecisionResult(
            status=outcome.status,
            confidence=outcome.confidence,
            risk_level=risk_level(outcome, fraud),  # type: ignore[arg-type]
            component_scores=outcome.scores,
            reasons=outcome.reasons,
            summary=template_summary(outcome),
        )
        return {
            "decision": decision,
            "_summary": f"{outcome.status.value} (confidence {outcome.confidence:.2f})",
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
