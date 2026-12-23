"""Sanctions and politically-exposed-person (PEP) screening providers."""

from __future__ import annotations

import logging
from datetime import date
from typing import Protocol

from app.core.config import Settings
from app.schemas.common import ComponentHealth
from app.schemas.verification import WatchlistMatch

logger = logging.getLogger(__name__)


class ScreeningProvider(Protocol):
    name: str

    @property
    def available(self) -> bool: ...

    @property
    def lists(self) -> list[str]: ...

    async def screen(self, name: str, birth_date: date | None) -> list[WatchlistMatch]: ...

    def health(self) -> ComponentHealth: ...


def build_screening_provider(settings: Settings) -> ScreeningProvider | None:
    """``None`` means screening is switched off; the agent then records ``not_screened``."""
    from app.screening.opensanctions import OpenSanctionsProvider
    from app.screening.watchlist import WATCHLIST_FILE, LocalWatchlistProvider

    choice = settings.screening_provider
    if choice == "none":
        return None
    if choice == "opensanctions":
        provider = OpenSanctionsProvider(
            settings.opensanctions_api_key,
            settings.opensanctions_api_url,
            settings.opensanctions_dataset,
            settings.screening_timeout_seconds,
        )
        if not provider.available:
            logger.warning("SCREENING_PROVIDER=opensanctions but OPENSANCTIONS_API_KEY is missing")
        return provider
    local = LocalWatchlistProvider(settings.watchlist_dir / WATCHLIST_FILE, settings.screening_match_threshold)
    if choice == "local" and not local.available:
        logger.warning("SCREENING_PROVIDER=local but %s does not exist", local.path)
    if choice == "auto" and not local.available:
        return None
    return local
