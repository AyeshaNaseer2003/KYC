"""FastAPI dependencies: container access, authentication and rate limiting."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Header, Request

from app.core.errors import AuthError, ForbiddenError
from app.core.security import ANONYMOUS, Principal, decode_access_token, resolve_api_key
from app.services.container import Container

UUID_PATTERN = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"


def get_container(request: Request) -> Container:
    return request.app.state.container


ContainerDep = Annotated[Container, Depends(get_container)]


def get_principal(
    container: ContainerDep,
    authorization: Annotated[str | None, Header()] = None,
    x_api_key: Annotated[str | None, Header()] = None,
) -> Principal:
    """Resolve the caller from ``Authorization: Bearer <jwt>`` or ``X-API-Key``."""
    settings = container.settings
    if authorization:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise AuthError("Authorization header must be 'Bearer <token>'")
        return decode_access_token(settings, token)
    if x_api_key:
        principal = resolve_api_key(settings, x_api_key)
        if principal is None:
            raise AuthError("Invalid API key", code="invalid_api_key")
        return principal
    return ANONYMOUS


PrincipalDep = Annotated[Principal, Depends(get_principal)]


def require_admin(principal: PrincipalDep) -> Principal:
    if principal.kind == "anonymous":
        raise AuthError("Admin authentication required")
    if not principal.is_admin:
        raise ForbiddenError("Admin role required")
    return principal


def require_trusted(principal: PrincipalDep) -> Principal:
    if not principal.is_trusted:
        raise AuthError("Admin token or API key required")
    return principal


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def submission_guard(request: Request, container: ContainerDep, principal: PrincipalDep) -> Principal:
    """Applied to public write endpoints: optional API-key enforcement + rate limit."""
    if container.settings.require_api_key and principal.kind == "anonymous":
        raise AuthError("X-API-Key header required", code="api_key_required")
    key = f"key:{principal.name}" if principal.kind != "anonymous" else f"ip:{client_ip(request)}"
    container.rate_limiter.check(f"{request.url.path}|{key}")
    return principal


AdminDep = Annotated[Principal, Depends(require_admin)]
TrustedDep = Annotated[Principal, Depends(require_trusted)]
SubmitterDep = Annotated[Principal, Depends(submission_guard)]
