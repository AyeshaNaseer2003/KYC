"""Schemas for auth, health and statistics endpoints."""

from __future__ import annotations

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=100)
    password: str = Field(..., min_length=1, max_length=200)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - OAuth2 token type, not a secret
    expires_in: int


class MeResponse(BaseModel):
    username: str
    role: str


class ComponentHealth(BaseModel):
    name: str
    available: bool
    detail: str = ""


class HealthResponse(BaseModel):
    status: str
    version: str
    environment: str
    database: str
    components: dict[str, ComponentHealth]


class DailyCount(BaseModel):
    date: str
    verified: int = 0
    rejected: int = 0
    manual_review: int = 0
    error: int = 0


class FlagCount(BaseModel):
    code: str
    count: int


class StatsResponse(BaseModel):
    total: int
    by_status: dict[str, int]
    pending_review: int
    auto_decision_rate: float | None
    average_confidence: float | None
    average_processing_ms: float | None
    daily: list[DailyCount]
    top_flags: list[FlagCount]
