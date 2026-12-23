"""Application service: orchestrates a verification from upload to stored result."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import logging
import secrets
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import cv2
import numpy as np

from app.core.config import Settings
from app.core.errors import ConflictError, InvalidUploadError, NotFoundError
from app.db.repository import VerificationRepository
from app.schemas.common import DailyCount, FlagCount, StatsResponse
from app.schemas.verification import (
    CheckSummary,
    ClientInfo,
    DocumentResult,
    FaceMatchResult,
    FaceMatchStrength,
    LivenessResult,
    ProgressStep,
    ReviewInfo,
    ReviewRequest,
    ScreeningResult,
    StepOutcome,
    SubmissionDetails,
    VerificationDetail,
    VerificationListItem,
    VerificationPage,
    VerificationProgress,
    VerificationReceipt,
    VerificationStatus,
)
from app.storage.files import IMAGE_KINDS, LocalFileStorage
from app.vision.image_io import decode_image, encode_jpeg

logger = logging.getLogger(__name__)

RECEIPT_MESSAGES = {
    VerificationStatus.VERIFIED: "Your identity has been verified.",
    VerificationStatus.REJECTED: "We could not verify your identity with the information provided.",
    VerificationStatus.MANUAL_REVIEW: "Your submission is being reviewed by our team. We will notify you shortly.",
    VerificationStatus.ERROR: "Something went wrong while processing your verification. Please try again.",
    VerificationStatus.PROCESSING: "Your verification is being processed.",
}


@dataclass
class OptionalCheck:
    """An on-demand check (liveness, screening) and its re-evaluation graph."""

    graph: Any
    available: Callable[[], bool]
    unavailable_reason: str


MAX_LIVENESS_FRAMES = 5


@dataclass
class Submission:
    document: bytes
    selfie: bytes | None  # optional: without it only the document is verified (OCR only)
    client: ClientInfo


class VerificationService:
    def __init__(
        self,
        repository: VerificationRepository,
        storage: LocalFileStorage,
        graph: Any,
        settings: Settings,
        checks: dict[str, OptionalCheck] | None = None,
    ):
        self.repository = repository
        self.storage = storage
        self.graph = graph
        self.settings = settings
        self.checks = checks or {}
        self._tasks: set[asyncio.Task] = set()

    # ------------------------------------------------------------------
    # Submission
    # ------------------------------------------------------------------
    def _validate(self, submission: Submission) -> None:
        limit = self.settings.max_upload_bytes
        for name, blob in (("document", submission.document), ("selfie", submission.selfie)):
            if blob is not None and len(blob) > limit:
                raise InvalidUploadError(
                    f"'{name}' exceeds the {self.settings.max_upload_mb:g} MB limit", details={"field": name}
                )

    async def _prepare(self, submission: Submission) -> tuple[str, dict[str, Any], str]:
        """Validate and decode the upload, store a ``processing`` record, return (id, state, token)."""
        self._validate(submission)
        document_image, selfie_image = await asyncio.to_thread(self._decode_all, submission)

        vid = str(uuid.uuid4())
        now = datetime.now(UTC)
        token = secrets.token_urlsafe(24)
        await self.repository.insert(
            {
                "_id": vid,
                "status": VerificationStatus.PROCESSING.value,
                "created_at": now,
                "updated_at": now,
                "client": submission.client.model_dump(),
                "search_text": "",
                "trace": [],
                "images": {},
                "progress": [],
                "progress_token_hash": hash_token(token),
            }
        )
        state = {
            "verification_id": vid,
            "now": now,
            "client": submission.client,
            "document_image": document_image,
            "selfie_image": selfie_image,
            "trace": [],
        }
        return vid, state, token

    async def submit(self, submission: Submission) -> dict[str, Any]:
        """Run the whole pipeline and return the finished record (the blocking API)."""
        vid, state, _ = await self._prepare(submission)
        await self._run(vid, state)
        return await self._require(vid)

    async def start(self, submission: Submission) -> tuple[dict[str, Any], str]:
        """Store the submission and run the pipeline in the background.

        Returns the ``processing`` record at once with the progress token; the
        submitter polls :meth:`progress` to watch each agent finish.
        """
        vid, state, token = await self._prepare(submission)
        task = asyncio.create_task(self._run(vid, state), name=f"verification-{vid}")
        self._tasks.add(task)  # keep a reference until it finishes
        task.add_done_callback(self._tasks.discard)
        return await self._require(vid), token

    async def _run(self, vid: str, state: dict[str, Any]) -> None:
        t0 = time.perf_counter()
        progress: list[dict[str, Any]] = []
        final: dict[str, Any] = state
        try:
            async for mode, chunk in self.graph.astream(state, stream_mode=["updates", "values"]):
                if mode == "values":
                    final = chunk
                    continue
                for agent, update in chunk.items():
                    progress.append(progress_entry(agent, update or {}))
                    await self.repository.update(vid, {"progress": list(progress), "updated_at": datetime.now(UTC)})
            if "decision" not in final:
                raise RuntimeError("the workflow ended without a decision")
        except Exception as exc:
            logger.exception("Verification %s failed", vid)
            await self.repository.update(
                vid,
                {
                    "status": VerificationStatus.ERROR.value,
                    "error": f"Pipeline failure: {exc}",
                    "updated_at": datetime.now(UTC),
                    "processing_ms": round((time.perf_counter() - t0) * 1000, 1),
                },
            )
            return

        images = await asyncio.to_thread(self._store_images, vid, final)
        await self.repository.update(vid, self._result_fields(final, images, t0))

    @staticmethod
    def _decode_all(submission: Submission) -> tuple[np.ndarray, np.ndarray | None]:
        document = decode_image(submission.document, field="document")
        selfie = decode_image(submission.selfie, field="selfie") if submission.selfie is not None else None
        return document, selfie

    def _store_images(self, vid: str, final: dict[str, Any]) -> dict[str, str]:
        sources = {
            "document": final.get("document_crop"),
            "document_face": final.get("document_face_crop"),
            "selfie": final.get("selfie_crop"),
        }
        stored = {}
        for kind, image in sources.items():
            if image is not None and getattr(image, "size", 0):
                stored[kind] = self.storage.save(vid, kind, encode_jpeg(image))
        return stored

    def _result_fields(self, final: dict[str, Any], images: dict[str, str], t0: float) -> dict[str, Any]:
        decision = final["decision"]
        document = final.get("document")
        embedding = final.get("selfie_embedding")
        if embedding is None:
            embedding = final.get("document_embedding")
        portrait = final.get("document_embedding")
        name = document.fields.full_name if document else None
        id_number = document.fields.id_number if document else None
        return {
            "status": decision.status.value,
            "updated_at": datetime.now(UTC),
            "processing_ms": round((time.perf_counter() - t0) * 1000, 1),
            "document": document.model_dump(mode="json") if document else None,
            "face_match": final["face_match"].model_dump(mode="json") if final.get("face_match") else None,
            "fraud": final["fraud"].model_dump(mode="json") if final.get("fraud") else None,
            "decision": decision.model_dump(mode="json"),
            "trace": [t.model_dump(mode="json") for t in final.get("trace", [])],
            "images": images,
            "id_number_hash": final.get("id_number_hash"),
            "face_embedding": _vector(embedding),
            "portrait_embedding": _vector(portrait),
            "search_text": " ".join(p for p in (name, id_number) if p).lower(),
        }

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------
    async def _require(self, vid: str) -> dict[str, Any]:
        record = await self.repository.get(vid)
        if record is None:
            raise NotFoundError(f"Verification {vid} not found")
        return record

    async def get(self, vid: str) -> dict[str, Any]:
        return await self._require(vid)

    async def progress(self, vid: str, token: str) -> VerificationProgress:
        """The submitter's live view; an unknown id and a wrong token look the same."""
        record = await self.repository.get(vid)
        expected = (record or {}).get("progress_token_hash")
        if not record or not expected or not token or not hmac.compare_digest(expected, hash_token(token)):
            raise NotFoundError(f"Verification {vid} not found")
        view = to_progress(record)
        if record["status"] != VerificationStatus.PROCESSING.value:
            view.result = to_receipt(record)
            view.result.details = await self.submission_details(record)
        return view

    async def list(self, *, status: str | None, query: str | None, page: int, page_size: int) -> VerificationPage:
        records, total = await self.repository.list(status=status, query=query, page=page, page_size=page_size)
        return VerificationPage(items=[to_list_item(r) for r in records], total=total, page=page, page_size=page_size)

    def image(self, vid: str, kind: str) -> bytes:
        if kind not in IMAGE_KINDS:
            raise NotFoundError(f"Unknown image kind '{kind}'")
        data = self.storage.load(vid, kind)
        if data is None:
            raise NotFoundError(f"No '{kind}' image stored for verification {vid}")
        return data

    async def submission_details(self, record: dict[str, Any]) -> SubmissionDetails | None:
        """The end user's view of their own submission (see ``SubmissionDetails``)."""
        if not record.get("document"):
            return None
        images = await asyncio.to_thread(self._preview_images, record["_id"])
        return to_submission_details(record, images)

    def _preview_images(self, vid: str) -> dict[str, str]:
        previews = {}
        for kind, max_side in PREVIEW_MAX_SIDE.items():
            data = self.storage.load(vid, kind)
            if data:
                previews[kind] = jpeg_data_url(data, max_side)
        return previews

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------
    async def review(self, vid: str, request: ReviewRequest, reviewer: str) -> dict[str, Any]:
        record = await self._require(vid)
        current = VerificationStatus(record["status"])
        if current == VerificationStatus.PROCESSING:
            raise ConflictError("Verification is still processing")
        now = datetime.now(UTC)
        review = ReviewInfo(
            reviewer=reviewer,
            decision=VerificationStatus(request.decision),
            notes=request.notes,
            reviewed_at=now,
            previous_status=current,
        )
        await self.repository.update(
            vid, {"status": request.decision, "review": review.model_dump(mode="json"), "updated_at": now}
        )
        return await self._require(vid)

    def check_available(self, name: str) -> bool:
        check = self.checks.get(name)
        return bool(check and check.available())

    async def run_check(
        self, vid: str, name: str, *, frames: list[bytes] | None = None, selfie: bytes | None = None
    ) -> dict[str, Any]:
        """Run an optional check (``face_match``, ``liveness`` or ``screening``) on a finished case.

        OCR is read from the stored record and never re-run; only the new check,
        the risk and the decision are evaluated again. ``face_match`` adds (or
        replaces) the selfie and compares it with the stored ID portrait.
        """
        check = self.checks.get(name)
        if check is None:
            raise NotFoundError(f"Unknown check '{name}'")
        if not check.available():
            raise ConflictError(check.unavailable_reason, code="check_unavailable")
        record = await self._require(vid)
        if record["status"] == VerificationStatus.PROCESSING.value:
            raise ConflictError("Verification is still processing")
        if not record.get("decision"):
            raise ConflictError("This verification has no result to add a check to")
        if record.get("review"):
            raise ConflictError("Already reviewed: run optional checks before the manual review")

        state = await self._state_from_record(record)
        if name == "face_match":
            if not selfie:
                raise InvalidUploadError("Send a selfie", details={"field": "selfie"})
            if len(selfie) > self.settings.max_upload_bytes:
                raise InvalidUploadError("The selfie exceeds the upload limit", details={"field": "selfie"})
            if state.get("document_embedding") is None:
                raise ConflictError("No face was found on the ID photo, so there is nothing to compare a selfie with")
            state["selfie_image"] = await asyncio.to_thread(decode_image, selfie, field="selfie")
            state.pop("selfie_embedding", None)
        if name == "liveness":
            if not frames:
                raise InvalidUploadError("Send at least one camera frame", details={"field": "frames"})
            if len(frames) > MAX_LIVENESS_FRAMES:
                raise InvalidUploadError(f"Send at most {MAX_LIVENESS_FRAMES} frames", details={"field": "frames"})
            for blob in frames:
                if len(blob) > self.settings.max_upload_bytes:
                    raise InvalidUploadError("A frame exceeds the upload limit", details={"field": "frames"})
            state["liveness_frames"] = await asyncio.to_thread(
                lambda: [decode_image(blob, field="frames") for blob in frames]
            )

        final = await check.graph.ainvoke(state)
        now = datetime.now(UTC)
        result = final[name]
        if hasattr(result, "checked_at"):
            result.checked_at = now
        decision = final["decision"]
        extra: dict[str, Any] = {}
        if name == "face_match":
            # The new selfie becomes the person's reference for later checks and fraud lookups.
            if final.get("selfie_embedding") is not None:
                extra["face_embedding"] = _vector(final["selfie_embedding"])
            if final.get("selfie_crop") is not None:
                path = await asyncio.to_thread(self.storage.save, vid, "selfie", encode_jpeg(final["selfie_crop"]))
                extra["images"] = {**(record.get("images") or {}), "selfie": path}
        await self.repository.update(
            vid,
            {
                **extra,
                name: result.model_dump(mode="json"),
                "fraud": final["fraud"].model_dump(mode="json"),
                "decision": decision.model_dump(mode="json"),
                "status": decision.status.value,
                "trace": list(record.get("trace") or []) + [t.model_dump(mode="json") for t in final["trace"]],
                "updated_at": now,
            },
        )
        return await self._require(vid)

    async def _state_from_record(self, record: dict[str, Any]) -> dict[str, Any]:
        """Rebuild the agents' state from a stored case, for a re-evaluation."""
        face = FaceMatchResult(**record["face_match"]) if record.get("face_match") else FaceMatchResult()
        person = await self.repository.get_face_embedding(record["_id"])
        portrait = await self.repository.get_face_embedding(record["_id"], "portrait_embedding")
        # Records stored before portrait_embedding existed: face_embedding is the portrait
        # only when no selfie face was matched.
        reference = portrait or (person if not face.selfie_face_found else None)
        state: dict[str, Any] = {
            "verification_id": record["_id"],
            "now": _aware(record["created_at"]),
            "client": ClientInfo(**(record.get("client") or {})),
            "document": DocumentResult(**record["document"]) if record.get("document") else DocumentResult(),
            "face_match": face,
            # face_embedding is the selfie's when one was matched, otherwise the ID portrait's.
            "selfie_embedding": np.asarray(person, dtype=np.float32) if person and face.selfie_face_found else None,
            "document_embedding": np.asarray(reference, dtype=np.float32) if reference else None,
            "trace": [],
        }
        # Earlier optional results stay in force: re-running one check keeps the other's flags.
        if record.get("liveness"):
            state["liveness"] = LivenessResult(**record["liveness"])
        if record.get("screening"):
            state["screening"] = ScreeningResult(**record["screening"])
        return state

    async def delete(self, vid: str) -> None:
        if not await self.repository.delete(vid):
            raise NotFoundError(f"Verification {vid} not found")
        await asyncio.to_thread(self.storage.delete, vid)

    async def stats(self, days: int) -> StatsResponse:
        now = datetime.now(UTC)
        rows = await self.repository.stats_rows(since=None)
        return compute_stats(rows, now, days)


# ----------------------------------------------------------------------
# Mapping helpers (pure functions)
# ----------------------------------------------------------------------
# Stored on the record but never part of any API response.
PRIVATE_KEYS = (
    "_id",
    "images",
    "face_embedding",
    "portrait_embedding",
    "search_text",
    "id_number_hash",
    "progress",
    "progress_token_hash",
)


def _vector(embedding: Any) -> list[float] | None:
    return [round(float(v), 6) for v in embedding] if embedding is not None else None


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# Agents in execution order, with the wording the submitter sees.
PROGRESS_STEPS = [
    ("document_agent", "Reading and validating the ID document"),
    ("face_match_agent", "Comparing the selfie with the ID photo"),
    ("fraud_agent", "Checking for fraud signals"),
    ("decision_agent", "Making the decision"),
]
# Document checks whose failure the submitter is told about (the receipt shows them too).
HARD_FAIL_CHECKS = {"document_not_expired": "The document has expired", "age_eligible": "Age requirement not met"}
FACE_NOTES = {
    "strong": ("passed", "Strong match"),
    "good": ("passed", "Good match"),
    "weak": ("review", "Weak match - a reviewer will compare them"),
    "no_match": ("failed", "The faces do not match"),
    "not_compared": ("review", "The faces could not be compared"),
    "not_provided": ("skipped", "Skipped: no face image provided"),
}


def progress_entry(agent: str, update: dict[str, Any]) -> dict[str, Any]:
    """A submitter-safe summary of one finished agent.

    Only the document and face steps report an outcome, at the same level of
    detail as the final receipt. Liveness, screening and fraud report
    ``completed`` and nothing else.
    """
    outcome, note = "completed", ""
    if agent == "document_agent" and update.get("document") is not None:
        document = update["document"]
        hard_fail = [
            HARD_FAIL_CHECKS[c.code] for c in document.checks if c.code in HARD_FAIL_CHECKS and c.passed is False
        ]
        if document.passed:
            outcome, note = "passed", f"{sum(c.passed is True for c in document.checks)} checks passed"
        elif hard_fail:
            outcome, note = "failed", hard_fail[0]
        else:
            outcome, note = "review", "Some details need a closer look"
    elif agent == "face_match_agent" and update.get("face_match") is not None:
        outcome, note = FACE_NOTES[face_match_strength(update["face_match"])]
    elif agent == "decision_agent" and update.get("decision") is not None:
        status = update["decision"].status
        outcome = {"verified": "passed", "rejected": "failed"}.get(status.value, "review")
        note = RECEIPT_MESSAGES[status]
    return {"agent": agent, "outcome": outcome, "note": note}


def to_progress(record: dict[str, Any]) -> VerificationProgress:
    finished = {entry["agent"]: entry for entry in record.get("progress") or []}
    processing = record["status"] == VerificationStatus.PROCESSING.value
    steps, running_assigned = [], False
    for key, label in PROGRESS_STEPS:
        step = ProgressStep(key=key, label=label)
        if key in finished:
            step.state = "done"
            step.outcome = finished[key]["outcome"]
            step.note = finished[key]["note"]
        elif processing and not running_assigned:
            step.state, running_assigned = "running", True
        steps.append(step)
    done = sum(s.state == "done" for s in steps)
    percent = 100 if not processing else round(100 * done / len(steps))
    return VerificationProgress(id=record["_id"], status=record["status"], percent=percent, steps=steps)


def image_urls(record: dict[str, Any], api_prefix: str) -> dict[str, str]:
    return {kind: f"{api_prefix}/verifications/{record['_id']}/images/{kind}" for kind in record.get("images", {})}


def to_detail(record: dict[str, Any], api_prefix: str) -> VerificationDetail:
    data = {k: v for k, v in record.items() if k not in PRIVATE_KEYS}
    return VerificationDetail(id=record["_id"], images=image_urls(record, api_prefix), **data)


def _step(passed: bool, failed: bool) -> str:
    return "passed" if passed else "failed" if failed else "review"


def to_receipt(record: dict[str, Any]) -> VerificationReceipt:
    status = VerificationStatus(record["status"])
    steps = None
    if record.get("decision"):
        detail = to_detail(record, "")
        flags = {f.code for f in detail.fraud.flags} if detail.fraud else set()
        doc, face = detail.document, detail.face_match
        doc_failed = bool(doc) and any(
            c.passed is False for c in doc.checks if c.code in ("document_not_expired", "age_eligible", "mrz_checksum")
        )
        steps = StepOutcome(
            document=_step(bool(doc and doc.passed), doc_failed),  # type: ignore[arg-type]
            face_match=_step(bool(face and face.matched), "FACE_MISMATCH" in flags),  # type: ignore[arg-type]
        )
    return VerificationReceipt(
        id=record["_id"],
        status=status,
        message=RECEIPT_MESSAGES[status],
        steps=steps,
        created_at=record["created_at"],
        processing_ms=record.get("processing_ms"),
    )


# Previews sent back to the submitter are downscaled to keep the response small.
PREVIEW_MAX_SIDE = {"document": 720, "document_face": 320, "selfie": 320}

# When one of these checks fails, the end user sees that it failed but not the
# detail: it says which MRZ field disagrees, which would help repair a forgery.
TAMPER_CHECKS = {"mrz_checksum", "mrz_consistency"}


def jpeg_data_url(data: bytes, max_side: int) -> str:
    image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is not None and max(image.shape[:2]) > max_side:
        scale = max_side / max(image.shape[:2])
        image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    if image is not None:
        data = encode_jpeg(image, quality=82)
    return "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")


def face_match_strength(face: FaceMatchResult | None) -> FaceMatchStrength:
    """A coarse label instead of the similarity, so thresholds cannot be probed."""
    if face is not None and not face.selfie_provided:
        return "not_provided"
    if face is None or not face.available or face.similarity is None:
        return "not_compared"
    if face.matched:
        return "strong" if face.score >= 0.925 else "good"  # 0.925 ~ match threshold + 0.15
    return "weak" if face.score > 0 else "no_match"  # score 0 = below the mismatch threshold


def to_submission_details(record: dict[str, Any], images: dict[str, str]) -> SubmissionDetails:
    detail = to_detail(record, "")
    doc, face = detail.document, detail.face_match
    assert doc is not None
    return SubmissionDetails(
        fields=doc.fields,
        ocr_text=doc.ocr_lines,
        card_detected=doc.card_detected,
        checks=[
            CheckSummary(
                code=c.code,
                label=c.label,
                passed=c.passed,
                detail="" if c.code in TAMPER_CHECKS and c.passed is False else c.detail,
            )
            for c in doc.checks
        ],
        document_face_found=bool(face and face.document_face_found) or doc.face_found,
        selfie_face_found=bool(face and face.selfie_face_found),
        face_match=face_match_strength(face),
        images=images,
    )


def to_list_item(record: dict[str, Any]) -> VerificationListItem:
    document = record.get("document") or {}
    fields = document.get("fields") or {}
    decision = record.get("decision") or {}
    fraud = record.get("fraud") or {}
    return VerificationListItem(
        id=record["_id"],
        status=record["status"],
        created_at=record["created_at"],
        full_name=fields.get("full_name"),
        id_number=fields.get("id_number"),
        confidence=decision.get("confidence"),
        risk_level=decision.get("risk_level"),
        flag_count=len(fraud.get("flags") or []),
        channel=(record.get("client") or {}).get("channel", "web"),
    )


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def compute_stats(rows: list[dict[str, Any]], now: datetime, days: int) -> StatsResponse:
    by_status: dict[str, int] = {s.value: 0 for s in VerificationStatus}
    confidences, durations = [], []
    flag_counts: dict[str, int] = {}
    auto_decided = decided = 0
    start_day = (now - timedelta(days=days - 1)).date()
    daily = {
        (start_day + timedelta(days=i)).isoformat(): DailyCount(date=(start_day + timedelta(days=i)).isoformat())
        for i in range(days)
    }

    for row in rows:
        status = row.get("status", "processing")
        by_status[status] = by_status.get(status, 0) + 1
        decision = row.get("decision") or {}
        if decision.get("confidence") is not None:
            confidences.append(float(decision["confidence"]))
        if row.get("processing_ms") is not None and status != "processing":
            durations.append(float(row["processing_ms"]))
        for flag in (row.get("fraud") or {}).get("flags") or []:
            flag_counts[flag["code"]] = flag_counts.get(flag["code"], 0) + 1
        if decision:
            decided += 1
            if decision.get("status") in ("verified", "rejected"):
                auto_decided += 1
        day = _aware(row["created_at"]).date().isoformat()
        if day in daily and status in ("verified", "rejected", "manual_review", "error"):
            setattr(daily[day], status, getattr(daily[day], status) + 1)

    return StatsResponse(
        total=len(rows),
        by_status=by_status,
        pending_review=by_status.get("manual_review", 0),
        auto_decision_rate=round(auto_decided / decided, 4) if decided else None,
        average_confidence=round(sum(confidences) / len(confidences), 4) if confidences else None,
        average_processing_ms=round(sum(durations) / len(durations), 1) if durations else None,
        daily=list(daily.values()),
        top_flags=[FlagCount(code=c, count=n) for c, n in sorted(flag_counts.items(), key=lambda kv: -kv[1])[:8]],
    )
