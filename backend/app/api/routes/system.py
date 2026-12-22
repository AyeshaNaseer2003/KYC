"""Auth, statistics and health endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from app import __version__
from app.api.deps import AdminDep, ContainerDep
from app.core.errors import AuthError
from app.core.security import create_access_token, verify_admin_credentials
from app.schemas.common import ComponentHealth, HealthResponse, LoginRequest, MeResponse, StatsResponse, TokenResponse

auth_router = APIRouter(prefix="/auth", tags=["auth"])
stats_router = APIRouter(tags=["admin"])
health_router = APIRouter(tags=["system"])


@auth_router.post("/login", response_model=TokenResponse, summary="Exchange admin credentials for a JWT")
async def login(body: LoginRequest, container: ContainerDep) -> TokenResponse:
    if not verify_admin_credentials(container.settings, body.username, body.password):
        raise AuthError("Invalid username or password", code="invalid_credentials")
    token, expires_in = create_access_token(container.settings, body.username)
    return TokenResponse(access_token=token, expires_in=expires_in)


@auth_router.get("/me", response_model=MeResponse, summary="Current admin identity")
async def me(admin: AdminDep) -> MeResponse:
    return MeResponse(username=admin.name, role="admin")


@stats_router.get("/stats", response_model=StatsResponse, summary="Dashboard statistics (admin)")
async def stats(container: ContainerDep, _: AdminDep, days: Annotated[int, Query(ge=1, le=90)] = 14) -> StatsResponse:
    return await container.verifications.stats(days)


@health_router.get("/health", response_model=HealthResponse, summary="Service and model health")
async def health(container: ContainerDep) -> HealthResponse:
    db_ok = await container.repository.ping()
    components = container.components.health()
    components["llm_narrator"] = ComponentHealth(
        name=container.settings.llm_model if container.narrator.enabled else "template",
        available=container.narrator.enabled,
        detail="" if container.narrator.enabled else "Set LLM_ENABLED=true to use Claude summaries",
    )
    return HealthResponse(
        status="ok" if db_ok else "degraded",
        version=__version__,
        environment=container.settings.environment,
        database=f"{container.repository.name}:{'up' if db_ok else 'down'}",
        components=components,
    )
