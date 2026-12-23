"""Shared LangGraph state for the verification workflow.

Each agent reads the keys it needs and returns a *partial* update containing
only the keys it owns. ``trace`` uses an additive reducer, so every agent
appends its own entry to the audit trail.
"""

from __future__ import annotations

import operator
from datetime import datetime
from typing import Annotated, TypedDict

import numpy as np

from app.schemas.verification import (
    AgentTrace,
    ClientInfo,
    DecisionResult,
    DocumentResult,
    FaceMatchResult,
    FraudResult,
    LivenessResult,
    ScreeningResult,
)
from app.vision.face import DetectedFace


class VerificationState(TypedDict, total=False):
    # ---- inputs (set by the verification service) ----
    verification_id: str
    now: datetime
    client: ClientInfo
    document_image: np.ndarray
    selfie_image: np.ndarray

    # ---- document agent ----
    document: DocumentResult
    document_crop: np.ndarray
    document_face: DetectedFace | None

    # ---- face match agent ----
    face_match: FaceMatchResult
    document_face_crop: np.ndarray | None
    selfie_crop: np.ndarray | None
    selfie_face: DetectedFace | None
    document_embedding: np.ndarray | None
    selfie_embedding: np.ndarray | None

    # ---- liveness agent (optional check) ----
    liveness_frames: list[np.ndarray]
    liveness: LivenessResult

    # ---- screening agent (optional check) ----
    screening: ScreeningResult

    # ---- fraud agent ----
    fraud: FraudResult
    id_number_hash: str | None

    # ---- decision agent ----
    decision: DecisionResult

    # ---- all agents ----
    trace: Annotated[list[AgentTrace], operator.add]
