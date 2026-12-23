"""Screening Agent - does the document holder appear on a sanctions or PEP list?

An optional check, run on demand once OCR and the face match have finished
(POST /verifications/{id}/checks/screening). It checks the name and date of
birth read by the Document Agent against the
configured provider (the local OFAC + UN watchlist, or the OpenSanctions API).
A potential match becomes a ``SANCTIONS_MATCH`` / ``PEP_MATCH`` high-severity
flag: the case goes to manual review, where a compliance officer confirms or
clears it. Name similarity alone is never grounds for an automatic rejection.

Screening that was configured but could not run (provider down, missing file)
also sends the case to review: a compliance check must not be skipped silently.
Results go only to signed-in console users and API-key clients; the progress
view and the applicant receipt never mention them (no tipping-off).
"""

from __future__ import annotations

from typing import Any

from app.agents.base import AsyncAgent
from app.agents.state import VerificationState
from app.schemas.verification import ScreeningResult
from app.screening import ScreeningProvider


class ScreeningAgent(AsyncAgent):
    name = "screening_agent"

    def __init__(self, provider: ScreeningProvider | None):
        self.provider = provider

    async def run(self, state: VerificationState) -> dict[str, Any]:
        provider = self.provider
        if provider is None:
            result = ScreeningResult(status="not_screened", detail="Watchlist screening is not configured")
            return {"screening": result, "_summary": "skipped: not configured"}
        if not provider.available:
            raise RuntimeError(f"{provider.name} is configured but not available (see /health)")

        document = state.get("document")
        fields = document.fields if document is not None else None
        name = fields.full_name if fields is not None else None
        result = ScreeningResult(provider=provider.name, lists=provider.lists, screened_name=name)
        if not name:
            result.detail = "Not screened: no name was read from the document"
            return {"screening": result, "_summary": result.detail}

        result.matches = await provider.screen(name, fields.date_of_birth if fields else None)
        if result.matches:
            result.status = "potential_match"
            top = result.matches[0]
            result.detail = f"{len(result.matches)} potential match(es); closest: {top.listed_name} ({top.list_name})"
        else:
            result.status = "clear"
            result.detail = "No match on the screened lists"
        return {"screening": result, "_summary": result.detail}

    def fallback(self, exc: Exception) -> dict[str, Any]:
        provider = self.provider.name if self.provider is not None else "none"
        return {
            "screening": ScreeningResult(status="error", provider=provider, detail=f"Screening failed: {exc}"),
            "_summary": f"error: {exc}",
        }
