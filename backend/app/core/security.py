"""Authentication primitives: admin JWTs, API keys and ID-number hashing."""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

import jwt

from app.core.config import Settings
from app.core.errors import AuthError

PrincipalKind = Literal["admin", "api_key", "anonymous"]


@dataclass(frozen=True)
class Principal:
    kind: PrincipalKind
    name: str

    @property
    def is_admin(self) -> bool:
        return self.kind == "admin"

    @property
    def is_trusted(self) -> bool:
        """Admins and API-key clients may read full verification results."""
        return self.kind in ("admin", "api_key")


ANONYMOUS = Principal(kind="anonymous", name="anonymous")


def verify_admin_credentials(settings: Settings, username: str, password: str) -> bool:
    user_ok = hmac.compare_digest(username.encode(), settings.admin_username.encode())
    pass_ok = hmac.compare_digest(password.encode(), settings.admin_password.encode())
    return user_ok and pass_ok


def create_access_token(settings: Settings, subject: str) -> tuple[str, int]:
    expires_in = settings.jwt_expires_minutes * 60
    now = datetime.now(UTC)
    payload = {
        "sub": subject,
        "role": "admin",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=expires_in)).timestamp()),
    }
    token = jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)
    return token, expires_in


def decode_access_token(settings: Settings, token: str) -> Principal:
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except jwt.ExpiredSignatureError as exc:
        raise AuthError("Access token expired", code="token_expired") from exc
    except jwt.PyJWTError as exc:
        raise AuthError("Invalid access token", code="invalid_token") from exc
    if payload.get("role") != "admin":
        raise AuthError("Token does not grant admin access", code="invalid_token")
    return Principal(kind="admin", name=str(payload.get("sub", "admin")))


def resolve_api_key(settings: Settings, key: str) -> Principal | None:
    for known_key, label in settings.api_key_map.items():
        if hmac.compare_digest(known_key.encode(), key.encode()):
            return Principal(kind="api_key", name=label)
    return None


def hash_id_number(settings: Settings, id_number: str | None) -> str | None:
    """Keyed hash of a normalised ID number, used for duplicate detection."""
    if not id_number:
        return None
    normalised = "".join(ch for ch in id_number.upper() if ch.isalnum())
    if not normalised:
        return None
    return hmac.new(settings.id_hash_salt.encode(), normalised.encode(), hashlib.sha256).hexdigest()
