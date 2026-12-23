"""Fraud Agent - cross-submission intelligence and risk aggregation.

Looks beyond the current request:

* the same ID number previously used with a *different* face (identity theft),
* the same face previously used with a *different* ID number (synthetic
  identities / multi-accounting),
* resubmission of an ID that was already rejected,
* submission velocity from one IP address,

and turns the upstream agents' findings into typed fraud flags: failed
document checks, a face mismatch, a failed liveness check and watchlist hits. The risk
score is ``1 - prod(1 - w_severity)`` over all flags.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import numpy as np

from app.agents.base import AsyncAgent
from app.agents.state import VerificationState
from app.core.config import Settings
from app.core.security import hash_id_number
from app.db.repository import VerificationRepository
from app.schemas.verification import (
    CheckResult,
    DocumentResult,
    FaceMatchResult,
    FraudFlag,
    FraudResult,
    LivenessResult,
    ScreeningResult,
    Severity,
)
from app.vision.face import FaceToolkit, cosine_similarity

SEVERITY_WEIGHT = {
    Severity.LOW: 0.10,
    Severity.MEDIUM: 0.30,
    Severity.HIGH: 0.60,
    Severity.CRITICAL: 0.90,
}

# (agent result attribute, check code) -> (flag code, severity, message)
CHECK_FLAGS: dict[tuple[str, str], tuple[str, Severity, str]] = {
    ("document", "document_not_expired"): ("EXPIRED_DOCUMENT", Severity.MEDIUM, "Document is expired"),
    ("document", "age_eligible"): ("UNDERAGE_OR_INVALID_DOB", Severity.MEDIUM, "Holder is under the minimum age"),
    ("document", "mrz_checksum"): (
        "MRZ_CHECKSUM_FAILED",
        Severity.HIGH,
        "MRZ check digits are invalid - possible tampering",
    ),
    ("document", "mrz_consistency"): ("MRZ_TEXT_MISMATCH", Severity.HIGH, "Printed data does not match the MRZ"),
    ("document", "color_document"): ("PHOTOCOPY_SUSPECTED", Severity.LOW, "Document looks like a grayscale copy"),
}


# Watchlist category -> (flag code, wording used in the flag message)
SCREENING_FLAGS = {
    "sanctions": ("SANCTIONS_MATCH", "a sanctions list"),
    "pep": ("PEP_MATCH", "a politically exposed persons list"),
    "watchlist": ("WATCHLIST_MATCH", "a watchlist"),
}


def liveness_flags(liveness: LivenessResult | None) -> list[FraudFlag]:
    if liveness is None:
        return []
    flags = []
    if liveness.passed is False:
        flags.append(
            FraudFlag(
                code="LIVENESS_FAILED",
                severity=Severity.HIGH,
                message="Live capture may be a photo of a printed picture or a screen",
            )
        )
    if liveness.same_person is False:
        flags.append(
            FraudFlag(
                code="LIVENESS_DIFFERENT_PERSON",
                severity=Severity.CRITICAL,
                message="A different person took the liveness check",
            )
        )
    elif liveness.same_person is None and liveness.face_similarity is not None:
        flags.append(
            FraudFlag(
                code="LIVENESS_IDENTITY_UNCONFIRMED",
                severity=Severity.HIGH,
                message=f"Live face only weakly matches the selfie (similarity {liveness.face_similarity:.2f})",
            )
        )
    return flags


def screening_flags(screening: ScreeningResult | None) -> list[FraudFlag]:
    if screening is None or not screening.matches:
        return []
    flags = []
    for category, (code, wording) in SCREENING_FLAGS.items():
        hits = [m for m in screening.matches if m.category == category]
        if hits:
            names = "; ".join(f"{m.listed_name} ({m.list_name})" for m in hits[:3])
            more = f" and {len(hits) - 3} more" if len(hits) > 3 else ""
            flags.append(
                FraudFlag(
                    code=code, severity=Severity.HIGH, message=f"Name resembles an entry on {wording}: {names}{more}"
                )
            )
    return flags


def aggregate_risk(flags: list[FraudFlag]) -> tuple[float, str]:
    remaining = 1.0
    for flag in flags:
        remaining *= 1.0 - SEVERITY_WEIGHT[flag.severity]
    risk = round(1.0 - remaining, 4)
    level = "high" if risk >= 0.7 else "medium" if risk >= 0.3 else "low"
    return risk, level


def _failed_codes(checks: list[CheckResult]) -> set[str]:
    return {c.code for c in checks if c.passed is False}


class FraudAgent(AsyncAgent):
    name = "fraud_agent"

    def __init__(self, repository: VerificationRepository, toolkit: FaceToolkit | None, settings: Settings):
        self.repository = repository
        self.toolkit = toolkit
        self.settings = settings

    def _thresholds(self) -> tuple[float, float]:
        embedder = self.toolkit.embedder if self.toolkit else None
        if embedder is None:
            return 0.35, 0.15
        return embedder.match_threshold, embedder.mismatch_threshold

    async def run(self, state: VerificationState) -> dict[str, Any]:
        vid = state["verification_id"]
        document: DocumentResult = state.get("document") or DocumentResult()
        face: FaceMatchResult = state.get("face_match") or FaceMatchResult()
        match_thr, mismatch_thr = self._thresholds()
        flags: list[FraudFlag] = []

        # ---- 1. signals derived from upstream agents ------------------
        failed = {"document": _failed_codes(document.checks)}
        for (source, code), (flag, severity, message) in CHECK_FLAGS.items():
            if code in failed[source]:
                flags.append(FraudFlag(code=flag, severity=severity, message=message))
        if face.similarity is not None and face.similarity < mismatch_thr:
            flags.append(
                FraudFlag(
                    code="FACE_MISMATCH",
                    severity=Severity.CRITICAL,
                    message=f"Selfie does not match the ID portrait (similarity {face.similarity:.2f})",
                )
            )

        flags += liveness_flags(state.get("liveness"))
        flags += screening_flags(state.get("screening"))

        # ---- 2. cross-submission checks -------------------------------
        id_hash = hash_id_number(self.settings, document.fields.id_number)
        live_emb = state.get("selfie_embedding")
        if live_emb is None:
            live_emb = state.get("document_embedding")

        if id_hash:
            previous = await self.repository.find_by_id_hash(id_hash, exclude_id=vid)
            different_face, rejected_before = [], []
            for rec in previous:
                emb = rec.get("face_embedding")
                if live_emb is not None and emb is not None:
                    if cosine_similarity(live_emb, np.asarray(emb)) < match_thr:
                        different_face.append(rec["_id"])
                if rec.get("status") == "rejected":
                    rejected_before.append(rec["_id"])
            if different_face:
                flags.append(
                    FraudFlag(
                        code="DUPLICATE_ID_DIFFERENT_FACE",
                        severity=Severity.CRITICAL,
                        message="This ID number was previously submitted by a different person",
                        related_verification_ids=different_face[:10],
                    )
                )
            if rejected_before:
                flags.append(
                    FraudFlag(
                        code="RESUBMISSION_AFTER_REJECTION",
                        severity=Severity.MEDIUM,
                        message="This ID number was rejected before",
                        related_verification_ids=rejected_before[:10],
                    )
                )

        if live_emb is not None:
            strict = match_thr + 0.10  # stricter to keep false positives rare
            reused = []
            for rec in await self.repository.face_candidates(exclude_id=vid):
                other_hash = rec.get("id_number_hash")
                if not other_hash or other_hash == id_hash:
                    continue
                if cosine_similarity(live_emb, np.asarray(rec["face_embedding"])) >= strict:
                    reused.append(rec["_id"])
            if reused:
                flags.append(
                    FraudFlag(
                        code="FACE_REUSED_WITH_DIFFERENT_ID",
                        severity=Severity.HIGH,
                        message="The same face was used with a different ID number",
                        related_verification_ids=reused[:10],
                    )
                )

        ip = state["client"].ip if state.get("client") else None
        if ip:
            since = state["now"] - timedelta(hours=1)
            recent = await self.repository.count_by_ip_since(ip, since, exclude_id=vid)
            if recent >= self.settings.velocity_max_per_hour:
                flags.append(
                    FraudFlag(
                        code="HIGH_VELOCITY",
                        severity=Severity.MEDIUM,
                        message=f"{recent} other submissions from this IP in the last hour",
                    )
                )

        risk, level = aggregate_risk(flags)
        result = FraudResult(flags=flags, risk_score=risk, risk_level=level)  # type: ignore[arg-type]
        summary = f"risk {risk:.2f} ({level}); flags: {', '.join(f.code for f in flags) or 'none'}"
        return {"fraud": result, "id_number_hash": id_hash, "_summary": summary}

    def fallback(self, exc: Exception) -> dict[str, Any]:
        flag = FraudFlag(
            code="FRAUD_CHECK_UNAVAILABLE", severity=Severity.MEDIUM, message=f"Fraud checks could not run: {exc}"
        )
        risk, level = aggregate_risk([flag])
        return {
            "fraud": FraudResult(flags=[flag], risk_score=risk, risk_level=level),  # type: ignore[arg-type]
            "id_number_hash": None,
            "_summary": f"error: {exc}",
        }
