"""Verification endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Form, Header, Path, Query, Request, Response, UploadFile, status

from app.api.deps import UUID_PATTERN, AdminDep, ContainerDep, SubmitterDep, TrustedDep, client_ip
from app.core.errors import InvalidUploadError
from app.schemas.verification import (
    ClientInfo,
    ReviewRequest,
    SubmissionAccepted,
    VerificationDetail,
    VerificationPage,
    VerificationProgress,
    VerificationReceipt,
    VerificationStatus,
)
from app.services.verification_service import Submission, to_detail, to_receipt

router = APIRouter(prefix="/verifications", tags=["verifications"])

VerificationId = Annotated[str, Path(pattern=UUID_PATTERN, description="Verification UUID")]


async def _read_upload(upload: UploadFile, field: str) -> bytes:
    content_type = (upload.content_type or "").lower()
    if content_type and not (content_type.startswith("image/") or content_type == "application/octet-stream"):
        raise InvalidUploadError(f"'{field}' must be an image, got {content_type}", details={"field": field})
    return await upload.read()


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=None,
    summary="Submit an identity verification",
    responses={
        201: {
            "description": "Anonymous callers receive a VerificationReceipt with `details` (their extracted "
            "data, document checks and a face-match strength); API-key and admin callers receive the full "
            "VerificationDetail.",
            "content": {
                "application/json": {
                    "schema": {
                        "oneOf": [
                            {"$ref": "#/components/schemas/VerificationReceipt"},
                            {"$ref": "#/components/schemas/VerificationDetail"},
                        ]
                    }
                }
            },
        },
        202: {
            "description": "With `wait=false`: the submission is stored and processed in the background. "
            "Poll `progress_url` with the `X-Progress-Token` header to watch each step finish.",
            "model": SubmissionAccepted,
        },
    },
)
async def create_verification(
    request: Request,
    response: Response,
    container: ContainerDep,
    principal: SubmitterDep,
    document: Annotated[UploadFile, File(description="Photo of the ID card / passport (front)")],
    selfie: Annotated[
        UploadFile | None,
        File(description="Optional: a front-facing photo of the person. Without it only the document is checked"),
    ] = None,
    external_reference: Annotated[str | None, Form(max_length=100, description="Your customer reference")] = None,
    wait: Annotated[
        bool, Query(description="false = return 202 at once and process in the background (see /progress)")
    ] = True,
) -> VerificationReceipt | VerificationDetail | SubmissionAccepted:
    submission = Submission(
        document=await _read_upload(document, "document"),
        selfie=await _read_upload(selfie, "selfie") if selfie is not None else None,
        client=ClientInfo(
            ip=client_ip(request),
            user_agent=request.headers.get("user-agent", "")[:300] or None,
            channel=f"api:{principal.name}" if principal.kind == "api_key" else "web",
            external_reference=external_reference,
        ),
    )
    # The response carries personal data (or a secret token); keep it out of caches.
    response.headers["Cache-Control"] = "no-store"
    if not wait:
        record, token = await container.verifications.start(submission)
        response.status_code = status.HTTP_202_ACCEPTED
        return SubmissionAccepted(
            id=record["_id"],
            status=record["status"],
            created_at=record["created_at"],
            progress_token=token,
            progress_url=f"{container.settings.api_prefix}/verifications/{record['_id']}/progress",
        )
    record = await container.verifications.submit(submission)
    if principal.is_trusted:
        return to_detail(record, container.settings.api_prefix)
    receipt = to_receipt(record)
    receipt.details = await container.verifications.submission_details(record)
    return receipt


@router.get("", response_model=VerificationPage, summary="List verifications (admin)")
async def list_verifications(
    container: ContainerDep,
    _: AdminDep,
    status_filter: Annotated[VerificationStatus | None, Query(alias="status")] = None,
    q: Annotated[str | None, Query(max_length=100, description="Search name, ID number or id prefix")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> VerificationPage:
    return await container.verifications.list(
        status=status_filter.value if status_filter else None, query=q, page=page, page_size=page_size
    )


@router.get("/{verification_id}", response_model=VerificationDetail, summary="Get full verification result")
async def get_verification(verification_id: VerificationId, container: ContainerDep, _: TrustedDep):
    record = await container.verifications.get(verification_id)
    return to_detail(record, container.settings.api_prefix)


@router.get(
    "/{verification_id}/receipt",
    response_model=VerificationReceipt,
    summary="Get the end-user receipt (status only)",
)
async def get_receipt(verification_id: VerificationId, container: ContainerDep):
    return to_receipt(await container.verifications.get(verification_id))


@router.get(
    "/{verification_id}/progress",
    response_model=VerificationProgress,
    summary="Live progress of a submission (submitter only)",
    responses={404: {"description": "Unknown id or wrong progress token"}},
)
async def get_progress(
    verification_id: VerificationId,
    container: ContainerDep,
    response: Response,
    x_progress_token: Annotated[str, Header(description="The progress_token returned by the 202 response")] = "",
) -> VerificationProgress:
    response.headers["Cache-Control"] = "no-store"
    return await container.verifications.progress(verification_id, x_progress_token)


@router.post(
    "/{verification_id}/checks/face_match",
    response_model=VerificationDetail,
    summary="Optional face match: add a selfie to a case and compare it with the ID photo (admin / API key)",
    responses={409: {"description": "No face model or no portrait on the ID, case still processing, or reviewed"}},
)
async def run_face_match_check(
    verification_id: VerificationId,
    container: ContainerDep,
    _: TrustedDep,
    selfie: Annotated[UploadFile, File(description="A clear, front-facing photo of the person")],
) -> VerificationDetail:
    blob = await _read_upload(selfie, "selfie")
    record = await container.verifications.run_check(verification_id, "face_match", selfie=blob)
    return to_detail(record, container.settings.api_prefix)


@router.post(
    "/{verification_id}/checks/liveness",
    response_model=VerificationDetail,
    summary="Optional liveness check on live camera frames (admin / API key)",
    responses={409: {"description": "No liveness model, case still processing, or already reviewed"}},
)
async def run_liveness_check(
    verification_id: VerificationId,
    container: ContainerDep,
    _: TrustedDep,
    frames: Annotated[list[UploadFile], File(description="1-5 frames captured live from the camera")],
) -> VerificationDetail:
    blobs = [await _read_upload(frame, "frames") for frame in frames]
    record = await container.verifications.run_check(verification_id, "liveness", frames=blobs)
    return to_detail(record, container.settings.api_prefix)


@router.post(
    "/{verification_id}/checks/screening",
    response_model=VerificationDetail,
    summary="Optional sanctions screening of the extracted name (admin / API key)",
    responses={409: {"description": "Screening not configured, case still processing, or already reviewed"}},
)
async def run_screening_check(
    verification_id: VerificationId, container: ContainerDep, _: TrustedDep
) -> VerificationDetail:
    record = await container.verifications.run_check(verification_id, "screening")
    return to_detail(record, container.settings.api_prefix)


@router.get(
    "/{verification_id}/images/{kind}",
    summary="Download an evidence image (document, document_face, selfie)",
    response_class=Response,
    responses={200: {"content": {"image/jpeg": {}}}},
)
async def get_image(
    verification_id: VerificationId,
    kind: Annotated[str, Path(pattern=r"^(document|document_face|selfie)$")],
    container: ContainerDep,
    _: TrustedDep,
) -> Response:
    data = container.verifications.image(verification_id, kind)
    return Response(content=data, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})


@router.post(
    "/{verification_id}/review",
    response_model=VerificationDetail,
    summary="Record a manual review decision (admin)",
)
async def review_verification(
    verification_id: VerificationId, body: ReviewRequest, container: ContainerDep, admin: AdminDep
):
    record = await container.verifications.review(verification_id, body, reviewer=admin.name)
    return to_detail(record, container.settings.api_prefix)


@router.delete(
    "/{verification_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Erase a verification and its images (admin, right-to-erasure)",
)
async def delete_verification(verification_id: VerificationId, container: ContainerDep, _: AdminDep) -> Response:
    await container.verifications.delete(verification_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
