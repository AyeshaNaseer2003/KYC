"""Application service: orchestrates a verification from upload to stored result."""

from __future__ import annotations

import asyncio
import base64
import logging
import time
import uuid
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
    FaceMatchResult,
    FaceMatchStrength,
    ReviewInfo,
    ReviewRequest,
    StepOutcome,
    SubmissionDetails,
    VerificationDetail,
    VerificationListItem,
    VerificationPage,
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
class Submission:
    document: bytes
    selfie: bytes
    client: ClientInfo


class VerificationService:
    def __init__(
        self,
        repository: VerificationRepository,
        storage: LocalFileStorage,
        graph: Any,
        settings: Settings,
    ):
        self.repository = repository
        self.storage = storage
        self.graph = graph
        self.settings = settings

    # ------------------------------------------------------------------
    # Submission
    # ------------------------------------------------------------------
    def _validate(self, submission: Submission) -> None:
        limit = self.settings.max_upload_bytes
        for name, blob in (("document", submission.document), ("selfie", submission.selfie)):
            if len(blob) > limit:
                raise InvalidUploadError(
                    f"'{name}' exceeds the {self.settings.max_upload_mb:g} MB limit", details={"field": name}
                )

    async def submit(self, submission: Submission) -> dict[str, Any]:
        self._validate(submission)
        document_image, selfie_image = await asyncio.to_thread(self._decode_all, submission)

        vid = str(uuid.uuid4())
        now = datetime.now(UTC)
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
            }
        )

        t0 = time.perf_counter()
        state = {
            "verification_id": vid,
            "now": now,
            "client": submission.client,
            "document_image": document_image,
            "selfie_image": selfie_image,
            "trace": [],
        }
        try:
            final = await self.graph.ainvoke(state)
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
            return await self._require(vid)

        images = await asyncio.to_thread(self._store_images, vid, final)
        await self.repository.update(vid, self._result_fields(final, images, t0))
        return await self._require(vid)

    @staticmethod
    def _decode_all(submission: Submission) -> tuple[np.ndarray, np.ndarray]:
        document = decode_image(submission.document, field="document")
        selfie = decode_image(submission.selfie, field="selfie")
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
            "face_embedding": [round(float(v), 6) for v in embedding] if embedding is not None else None,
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
def image_urls(record: dict[str, Any], api_prefix: str) -> dict[str, str]:
    return {kind: f"{api_prefix}/verifications/{record['_id']}/images/{kind}" for kind in record.get("images", {})}


def to_detail(record: dict[str, Any], api_prefix: str) -> VerificationDetail:
    data = {
        k: v for k, v in record.items() if k not in ("_id", "images", "face_embedding", "search_text", "id_number_hash")
    }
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
