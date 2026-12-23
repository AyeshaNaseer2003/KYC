"""Unit tests: security, settings, fraud agent and statistics (FR-08, FR-10, FR-12, NFR-03)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import jwt
import numpy as np
import pytest

from app.agents.fraud_agent import FraudAgent, aggregate_risk
from app.core.errors import AuthError
from app.core.security import create_access_token, decode_access_token, hash_id_number, resolve_api_key
from app.schemas.verification import (
    CheckResult,
    ClientInfo,
    DocumentFields,
    DocumentResult,
    FaceMatchResult,
    FraudFlag,
    Severity,
)
from app.services.verification_service import compute_stats, face_match_strength, to_submission_details
from tests.fakes import fake_toolkit

pytestmark = pytest.mark.anyio


# ------------------------------------------------------------- security ----
async def test_jwt_round_trip(settings):
    token, expires_in = create_access_token(settings, "alice")
    principal = decode_access_token(settings, token)
    assert principal.kind == "admin" and principal.name == "alice"
    assert expires_in == settings.jwt_expires_minutes * 60


async def test_expired_or_forged_tokens_are_rejected(settings):
    expired = jwt.encode({"sub": "a", "role": "admin", "exp": 1}, settings.jwt_secret, algorithm="HS256")
    with pytest.raises(AuthError):
        decode_access_token(settings, expired)
    forged = jwt.encode({"sub": "a", "role": "admin"}, "wrong-secret", algorithm="HS256")
    with pytest.raises(AuthError):
        decode_access_token(settings, forged)
    unsigned = jwt.encode({"sub": "a", "role": "admin", "exp": 9_999_999_999}, None, algorithm="none")
    with pytest.raises(AuthError):
        decode_access_token(settings, unsigned)


async def test_api_keys_resolve_to_labels(settings):
    assert resolve_api_key(settings, "test-key-123").name == "acme-bank"
    assert resolve_api_key(settings, "nope") is None


async def test_id_hash_is_normalised_and_keyed(settings):
    assert hash_id_number(settings, "35202-1234567-1") == hash_id_number(settings, "352021234567 1")
    assert hash_id_number(settings, None) is None
    assert "35202" not in hash_id_number(settings, "35202-1234567-1")


# ---------------------------------------------------------------- fraud ----
def unit(i: int) -> np.ndarray:
    v = np.zeros(16, dtype=np.float32)
    v[i] = 1.0
    return v


async def run_fraud(settings, repository, *, id_number: str, embedding: np.ndarray, ip: str = "10.0.0.1"):
    agent = FraudAgent(repository, fake_toolkit(), settings)
    state = {
        "verification_id": "current",
        "now": datetime.now(UTC),
        "client": ClientInfo(ip=ip),
        "document": DocumentResult(fields=DocumentFields(id_number=id_number)),
        "selfie_embedding": embedding,
    }
    return (await agent(state))["fraud"]


async def seed(repository, settings, vid: str, id_number: str, embedding: np.ndarray, status="verified", ip="1.1.1.1"):
    await repository.insert(
        {
            "_id": vid,
            "status": status,
            "created_at": datetime.now(UTC),
            "client": {"ip": ip},
            "id_number_hash": hash_id_number(settings, id_number),
            "face_embedding": embedding.tolist(),
        }
    )


async def test_same_id_with_different_face_is_critical(settings, repository):
    await seed(repository, settings, "prev", "35202-1234567-1", unit(1))
    fraud = await run_fraud(settings, repository, id_number="35202-1234567-1", embedding=unit(2))
    flag = next(f for f in fraud.flags if f.code == "DUPLICATE_ID_DIFFERENT_FACE")
    assert flag.severity == Severity.CRITICAL and flag.related_verification_ids == ["prev"]


async def test_same_face_with_different_id_is_flagged(settings, repository):
    await seed(repository, settings, "prev", "11111-1111111-1", unit(3))
    fraud = await run_fraud(settings, repository, id_number="35202-1234567-1", embedding=unit(3))
    assert "FACE_REUSED_WITH_DIFFERENT_ID" in {f.code for f in fraud.flags}


async def test_returning_customer_is_not_flagged(settings, repository):
    await seed(repository, settings, "prev", "35202-1234567-1", unit(4))
    fraud = await run_fraud(settings, repository, id_number="35202-1234567-1", embedding=unit(4))
    assert fraud.flags == [] and fraud.risk_level == "low"


async def test_resubmission_after_rejection_and_velocity(settings, repository):
    settings.velocity_max_per_hour = 2
    await seed(repository, settings, "r1", "35202-1234567-1", unit(5), status="rejected", ip="9.9.9.9")
    await seed(repository, settings, "r2", "99999-9999999-9", unit(6), ip="9.9.9.9")
    fraud = await run_fraud(settings, repository, id_number="35202-1234567-1", embedding=unit(5), ip="9.9.9.9")
    codes = {f.code for f in fraud.flags}
    assert {"RESUBMISSION_AFTER_REJECTION", "HIGH_VELOCITY"} <= codes


async def test_risk_aggregation_is_monotonic():
    low = aggregate_risk([FraudFlag(code="A", severity=Severity.LOW, message="")])
    high = aggregate_risk(
        [
            FraudFlag(code="A", severity=Severity.LOW, message=""),
            FraudFlag(code="B", severity=Severity.HIGH, message=""),
        ]
    )
    assert aggregate_risk([]) == (0.0, "low")
    assert low[0] < high[0] and high[1] == "medium"


# ---------------------------------------------------------------- stats ----
async def test_compute_stats():
    now = datetime(2026, 12, 22, 12, tzinfo=UTC)
    rows = [
        {
            "status": "verified",
            "created_at": now,
            "processing_ms": 100.0,
            "decision": {"status": "verified", "confidence": 0.9},
            "fraud": {"flags": []},
        },
        {
            "status": "manual_review",
            "created_at": now - timedelta(days=1),
            "processing_ms": 300.0,
            "decision": {"status": "manual_review", "confidence": 0.6},
            "fraud": {"flags": [{"code": "X"}]},
        },
        {
            "status": "rejected",
            "created_at": now - timedelta(days=40),
            "processing_ms": 200.0,
            "decision": {"status": "rejected", "confidence": 0.2},
            "fraud": {"flags": [{"code": "X"}]},
        },
    ]
    stats = compute_stats(rows, now, days=7)
    assert stats.total == 3
    assert stats.by_status["verified"] == 1 and stats.pending_review == 1
    assert stats.auto_decision_rate == pytest.approx(2 / 3, abs=1e-3)
    assert stats.average_processing_ms == 200.0
    assert len(stats.daily) == 7 and stats.daily[-1].verified == 1
    assert stats.top_flags[0].code == "X" and stats.top_flags[0].count == 2


async def test_env_example_is_a_valid_configuration():
    """Copying .env.example to .env must give a working configuration (values arrive as text)."""
    from pathlib import Path

    from app.core.config import Settings

    example = Path(__file__).resolve().parents[2] / ".env.example"
    settings = Settings(_env_file=example)
    assert settings.verify_threshold == 0.80 and settings.max_upload_mb == 8
    assert settings.api_key_map == {"sk_demo_change_me": "demo-partner"}


async def test_obsolete_settings_in_env_are_ignored(tmp_path):
    """An older .env that still lists the removed liveness settings must keep working."""
    from app.core.config import Settings

    env = tmp_path / ".env"
    env.write_text("LIVENESS_YAW_SIGN=1\nMIN_SELFIE_FRAMES=3\nCHALLENGE_TTL_SECONDS=180\nMIN_AGE_YEARS=21\n")
    assert Settings(_env_file=env).min_age_years == 21


# ------------------------------------------------------- end-user details ----
@pytest.mark.parametrize(
    ("face", "expected"),
    [
        (None, "not_compared"),
        (FaceMatchResult(available=False), "not_compared"),
        (FaceMatchResult(available=True, similarity=None), "not_compared"),
        (FaceMatchResult(available=True, similarity=0.7, matched=True, score=1.0), "strong"),
        (FaceMatchResult(available=True, similarity=0.4, matched=True, score=0.76), "good"),
        (FaceMatchResult(available=True, similarity=0.3, matched=False, score=0.4), "weak"),
        (FaceMatchResult(available=True, similarity=0.1, matched=False, score=0.0), "no_match"),
    ],
)
def test_face_match_strength_is_a_coarse_label(face, expected):
    assert face_match_strength(face) == expected


def test_submission_details_hide_tamper_check_details():
    document = DocumentResult(
        checks=[
            CheckResult(
                code="mrz_consistency", label="Printed data matches the MRZ", passed=False, detail="name differs"
            ),
            CheckResult(code="document_not_expired", label="Document is not expired", passed=True, detail="valid"),
            CheckResult(code="mrz_checksum", label="MRZ check digits", passed=None, detail="No MRZ on document"),
        ]
    )
    now = datetime.now(UTC)
    record = {
        "_id": "x",
        "status": "manual_review",
        "created_at": now,
        "updated_at": now,
        "client": ClientInfo().model_dump(),
        "document": document.model_dump(),
    }
    checks = {c.code: c for c in to_submission_details(record, {}).checks}
    assert checks["mrz_consistency"].passed is False and checks["mrz_consistency"].detail == ""
    assert checks["document_not_expired"].detail == "valid"
    assert checks["mrz_checksum"].detail == "No MRZ on document"  # only failures are hidden
