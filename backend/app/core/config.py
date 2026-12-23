"""Application configuration.

All settings are read from environment variables (or a ``.env`` file in the
backend directory). Every variable is documented in ``backend/.env.example``.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Application -------------------------------------------------------
    app_name: str = "KYC Sentinel"
    environment: Literal["development", "production", "test"] = "development"
    api_prefix: str = "/api/v1"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    log_level: str = "INFO"

    # --- Persistence -------------------------------------------------------
    database_backend: Literal["mongo", "memory"] = "memory"
    mongo_uri: str = "mongodb://localhost:27017"
    mongo_db: str = "kyc_sentinel"
    storage_dir: Path = BACKEND_DIR / "storage"
    models_dir: Path = BACKEND_DIR / "models"

    # --- Security ----------------------------------------------------------
    jwt_secret: str = "dev-only-change-me-please-32-bytes-min"
    jwt_algorithm: str = "HS256"
    jwt_expires_minutes: int = 480
    admin_username: str = "admin"
    admin_password: str = "admin123"
    # Comma separated "label:key" pairs, e.g. "acme-bank:sk_live_123,clinic:sk_live_456"
    api_keys: str = ""
    # When true, POST /verifications requires X-API-Key.
    require_api_key: bool = False
    rate_limit_per_minute: int = 30
    # Salt used to hash ID numbers for duplicate detection (never stored in clear in indexes).
    id_hash_salt: str = "dev-only-salt"

    # --- Upload limits -----------------------------------------------------
    max_upload_mb: float = 8.0

    # --- AI components -----------------------------------------------------
    card_detector: Literal["auto", "yolo", "contour"] = "auto"
    ocr_engine: Literal["auto", "paddle", "rapid", "none"] = "auto"
    face_engine: Literal["auto", "arcface", "sface", "none"] = "auto"
    yolo_weights: str = "id_card_yolo.pt"
    yunet_model: str = "face_detection_yunet_2023mar.onnx"
    arcface_model: str = "w600k_r50.onnx"
    sface_model: str = "face_recognition_sface_2021dec.onnx"
    warmup_models: bool = False

    # --- Liveness (passive anti-spoofing on the selfie) ----------------------
    liveness_engine: Literal["auto", "minifas", "none"] = "auto"
    liveness_model: str = "face_antispoof_minifasnet_v2se.onnx"
    # Minimum probability that the selfie shows a live face; below it the case goes to review.
    liveness_threshold: float = Field(0.5, ge=0, le=1)

    # --- Watchlist screening (sanctions / PEP) ------------------------------
    # auto = the local watchlist when scripts/download_watchlists.py has built it, else off.
    # opensanctions = the hosted OpenSanctions API (sends name and date of birth to it; licence required).
    screening_provider: Literal["auto", "local", "opensanctions", "none"] = "auto"
    watchlist_dir: Path = BACKEND_DIR / "data" / "watchlists"
    screening_match_threshold: float = Field(0.90, ge=0.5, le=1)
    opensanctions_api_key: str = ""
    opensanctions_api_url: str = "https://api.opensanctions.org"
    opensanctions_dataset: str = "default"
    screening_timeout_seconds: float = Field(8.0, gt=0, le=60)

    # --- Decision policy ---------------------------------------------------
    verify_threshold: float = Field(0.80, ge=0, le=1)
    reject_threshold: float = Field(0.45, ge=0, le=1)
    min_age_years: int = 18
    velocity_max_per_hour: int = 5

    # --- Derived helpers ---------------------------------------------------
    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def api_key_map(self) -> dict[str, str]:
        """Map of API key -> client label."""
        result: dict[str, str] = {}
        for pair in self.api_keys.split(","):
            pair = pair.strip()
            if not pair:
                continue
            label, sep, key = pair.partition(":")
            if not sep:  # bare key without label
                label, key = "default", label
            result[key.strip()] = label.strip()
        return result

    @property
    def max_upload_bytes(self) -> int:
        return int(self.max_upload_mb * 1024 * 1024)

    def model_path(self, filename: str) -> Path:
        path = Path(filename)
        return path if path.is_absolute() else self.models_dir / path

    def insecure_defaults(self) -> list[str]:
        """Return the names of security settings still using development defaults."""
        problems = []
        if self.jwt_secret.startswith("dev-only"):
            problems.append("JWT_SECRET")
        if self.admin_password == "admin123":
            problems.append("ADMIN_PASSWORD")
        if self.id_hash_salt.startswith("dev-only"):
            problems.append("ID_HASH_SALT")
        if any(key == "sk_demo_change_me" for key in self.api_key_map):
            problems.append("API_KEYS")
        return problems


@lru_cache
def get_settings() -> Settings:
    return Settings()
