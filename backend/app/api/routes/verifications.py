"""Verification endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Form, Path, Query, Request, Response, UploadFile, status

from app.api.deps import UUID_PATTERN, AdminDep, ContainerDep, SubmitterDep, TrustedDep, client_ip
from app.core.errors import InvalidUploadError
from app.schemas.verification import (
    ClientInfo,
    ReviewRequest,
    VerificationDetail,
    VerificationPage,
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
        }
    },
)
async def create_verification(
    request: Request,
    response: Response,
    container: ContainerDep,
    principal: SubmitterDep,
    document: Annotated[UploadFile, File(description="Photo of the ID card / passport (front)")],
    selfie: Annotated[UploadFile, File(description="A clear, front-facing photo of the person")],
    external_reference: Annotated[str | None, Form(max_length=100, description="Your customer reference")] = None,
) -> VerificationReceipt | VerificationDetail:
    submission = Submission(
        document=await _read_upload(document, "document"),
        selfie=await _read_upload(selfie, "selfie"),
        client=ClientInfo(
            ip=client_ip(request),
            user_agent=request.headers.get("user-agent", "")[:300] or None,
            channel=f"api:{principal.name}" if principal.kind == "api_key" else "web",
            external_reference=external_reference,
        ),
    )
    record = await container.verifications.submit(submission)
    # The response carries personal data from the document; keep it out of caches.
    response.headers["Cache-Control"] = "no-store"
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
