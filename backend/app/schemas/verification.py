"""Pydantic models shared by the agents, the persistence layer and the API.

These models are the single source of truth for the verification result
format. ``frontend/src/api/types.ts`` mirrors them field-for-field.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field


class VerificationStatus(StrEnum):
    PROCESSING = "processing"
    VERIFIED = "verified"
    REJECTED = "rejected"
    MANUAL_REVIEW = "manual_review"
    ERROR = "error"


class Severity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


RiskLevel = Literal["low", "medium", "high"]


class CheckResult(BaseModel):
    """A single validation check performed by an agent.

    ``passed`` is ``None`` when the check could not be evaluated (e.g. the
    required model is not installed or the input was missing).
    """

    code: str
    label: str
    passed: bool | None
    detail: str = ""
    score: float | None = None
    weight: float = 1.0


# --------------------------------------------------------------------------
# Document agent
# --------------------------------------------------------------------------
class DocumentFields(BaseModel):
    full_name: str | None = None
    id_number: str | None = None
    date_of_birth: date | None = None
    expiry_date: date | None = None
    issue_date: date | None = None
    nationality: str | None = None
    sex: str | None = None
    document_type: str | None = None


class MrzInfo(BaseModel):
    format: Literal["TD1", "TD3"]
    document_number: str
    surname: str
    given_names: str
    nationality: str
    birth_date: date | None
    expiry_date: date | None
    sex: str
    checks: dict[str, bool]
    valid: bool


class DocumentResult(BaseModel):
    available: bool = True  # False when the document agent failed
    card_detected: bool = False
    card_detector: str = "none"
    card_confidence: float = 0.0
    ocr_engine: str = "none"
    ocr_lines: list[str] = Field(default_factory=list)
    ocr_mean_confidence: float | None = None
    fields: DocumentFields = Field(default_factory=DocumentFields)
    field_confidence: dict[str, float] = Field(default_factory=dict)
    mrz: MrzInfo | None = None
    face_found: bool = False
    checks: list[CheckResult] = Field(default_factory=list)
    score: float = 0.0
    passed: bool = False


# --------------------------------------------------------------------------
# Face match agent
# --------------------------------------------------------------------------
class FaceMatchResult(BaseModel):
    available: bool = False
    model: str = "none"
    document_face_found: bool = False
    selfie_face_found: bool = False
    # False when the case was submitted without a selfie (OCR only); a face match
    # can be added later with POST /verifications/{id}/checks/face_match.
    selfie_provided: bool = True
    similarity: float | None = None
    threshold: float | None = None
    matched: bool | None = None
    score: float = 0.0
    detail: str = ""


# --------------------------------------------------------------------------
# Liveness agent
# --------------------------------------------------------------------------
class LivenessResult(BaseModel):
    """Optional liveness check on frames captured live from the camera.

    ``passed`` (presentation attack) and ``same_person`` (identity) are ``None``
    when they could not be evaluated, which never counts against the person.
    """

    available: bool = False
    model: str = "none"
    passed: bool | None = None
    score: float | None = None  # median probability that the frames show a live face
    threshold: float | None = None
    frames_evaluated: int = 0
    same_person: bool | None = None  # live face vs the face already verified for this case
    face_similarity: float | None = None
    detail: str = ""
    checked_at: datetime | None = None


# --------------------------------------------------------------------------
# Screening agent
# --------------------------------------------------------------------------
# "watchlist" covers other risk lists a provider may return (debarment, wanted persons).
WatchlistCategory = Literal["sanctions", "pep", "watchlist"]
ScreeningStatus = Literal["clear", "potential_match", "not_screened", "error"]


class WatchlistMatch(BaseModel):
    list_name: str
    category: WatchlistCategory
    entry_id: str
    listed_name: str
    matched_name: str
    score: float  # name similarity, 0..1
    birth_dates: list[str] = Field(default_factory=list)
    birth_date_match: bool | None = None  # None = could not be compared
    programs: list[str] = Field(default_factory=list)
    url: str | None = None


class ScreeningResult(BaseModel):
    status: ScreeningStatus = "not_screened"
    provider: str = "none"
    lists: list[str] = Field(default_factory=list)
    screened_name: str | None = None
    matches: list[WatchlistMatch] = Field(default_factory=list)
    detail: str = ""
    checked_at: datetime | None = None


# --------------------------------------------------------------------------
# Fraud agent
# --------------------------------------------------------------------------
class FraudFlag(BaseModel):
    code: str
    severity: Severity
    message: str
    related_verification_ids: list[str] = Field(default_factory=list)


class FraudResult(BaseModel):
    flags: list[FraudFlag] = Field(default_factory=list)
    risk_score: float = 0.0
    risk_level: RiskLevel = "low"


# --------------------------------------------------------------------------
# Decision agent
# --------------------------------------------------------------------------
class ComponentScores(BaseModel):
    document: float = 0.0
    face_match: float = 0.0
    fraud_risk: float = 0.0


class DecisionResult(BaseModel):
    status: VerificationStatus
    confidence: float
    risk_level: RiskLevel
    component_scores: ComponentScores
    reasons: list[str] = Field(default_factory=list)
    summary: str = ""
    decided_by: Literal["agent", "reviewer"] = "agent"


class AgentTrace(BaseModel):
    agent: str
    started_at: datetime
    duration_ms: float
    status: Literal["ok", "error"] = "ok"
    summary: str = ""


class ReviewInfo(BaseModel):
    reviewer: str
    decision: VerificationStatus
    notes: str = ""
    reviewed_at: datetime
    previous_status: VerificationStatus


class ClientInfo(BaseModel):
    ip: str | None = None
    user_agent: str | None = None
    channel: str = "web"
    external_reference: str | None = None


# --------------------------------------------------------------------------
# API response models
# --------------------------------------------------------------------------
class StepOutcome(BaseModel):
    document: Literal["passed", "failed", "review"]
    face_match: Literal["passed", "failed", "review"]


FaceMatchStrength = Literal["strong", "good", "weak", "no_match", "not_compared", "not_provided"]


class CheckSummary(BaseModel):
    """A check as shown to the end user: no score or weight."""

    code: str
    label: str
    passed: bool | None
    detail: str = ""


class SubmissionDetails(BaseModel):
    """What the person who just submitted may see about their own submission.

    Returned only in the response to ``POST /verifications``, never by the public
    receipt endpoint, which anyone holding the id can call. Exact face similarity,
    thresholds, confidence and fraud signals are deliberately absent: they would let
    an attacker tune a forged photo until it just passes.
    """

    fields: DocumentFields
    ocr_text: list[str] = Field(default_factory=list)
    card_detected: bool = False
    checks: list[CheckSummary] = Field(default_factory=list)
    document_face_found: bool = False
    selfie_face_found: bool = False
    face_match: FaceMatchStrength = "not_compared"
    # JPEG data URLs keyed by kind: "document", "document_face", "selfie".
    images: dict[str, str] = Field(default_factory=dict)


class VerificationReceipt(BaseModel):
    """Minimal result returned to anonymous end users.

    It intentionally hides fraud signals and scoring internals so that
    fraudsters cannot probe the system. ``details`` is filled only in the
    response to the submission itself.
    """

    id: str
    status: VerificationStatus
    message: str
    steps: StepOutcome | None = None
    created_at: datetime
    processing_ms: float | None = None
    details: SubmissionDetails | None = None


StepState = Literal["pending", "running", "done"]
StepOutcomeLabel = Literal["passed", "failed", "review", "completed", "skipped"]


class ProgressStep(BaseModel):
    """One agent's progress in the main run, as shown to the submitter.

    The fraud step only ever reports ``completed``. The optional liveness and
    sanctions checks run later, on demand, and are not part of this view.
    """

    key: str
    label: str
    state: StepState = "pending"
    outcome: StepOutcomeLabel | None = None
    note: str = ""


class VerificationProgress(BaseModel):
    id: str
    status: VerificationStatus
    percent: int
    steps: list[ProgressStep]
    # Filled once processing has finished: the receipt with the submitter's details.
    result: VerificationReceipt | None = None


class SubmissionAccepted(BaseModel):
    """Response to ``POST /verifications?wait=false``: processing continues in the background."""

    id: str
    status: VerificationStatus
    created_at: datetime
    # Secret for GET /verifications/{id}/progress; only the submitter receives it.
    progress_token: str
    progress_url: str


class VerificationDetail(BaseModel):
    """Full verification record, returned to admins and API-key clients."""

    id: str
    status: VerificationStatus
    created_at: datetime
    updated_at: datetime
    processing_ms: float | None = None
    client: ClientInfo
    document: DocumentResult | None = None
    face_match: FaceMatchResult | None = None
    liveness: LivenessResult | None = None
    screening: ScreeningResult | None = None
    fraud: FraudResult | None = None
    decision: DecisionResult | None = None
    trace: list[AgentTrace] = Field(default_factory=list)
    review: ReviewInfo | None = None
    images: dict[str, str] = Field(default_factory=dict)
    error: str | None = None


class VerificationListItem(BaseModel):
    id: str
    status: VerificationStatus
    created_at: datetime
    full_name: str | None = None
    id_number: str | None = None
    confidence: float | None = None
    risk_level: RiskLevel | None = None
    flag_count: int = 0
    channel: str = "web"


class VerificationPage(BaseModel):
    items: list[VerificationListItem]
    total: int
    page: int
    page_size: int


class ReviewRequest(BaseModel):
    decision: Literal["verified", "rejected"]
    notes: str = Field("", max_length=2000)
