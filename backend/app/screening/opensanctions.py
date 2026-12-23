"""Optional screening through the hosted OpenSanctions matching API.

Adds politically exposed persons (PEPs) and many more sanctions and watchlists
than the free local list. It is off unless ``SCREENING_PROVIDER=opensanctions``
and ``OPENSANCTIONS_API_KEY`` are set, because:

* every check sends the customer's name and date of birth to a third party
  (record this in your privacy notice and data-processing agreement), and
* OpenSanctions data is licensed CC BY-NC 4.0: business use needs a commercial
  licence or a paid API plan (https://www.opensanctions.org/licensing/).

API reference: https://www.opensanctions.org/docs/api/request/
"""

from __future__ import annotations

import asyncio
import json
import urllib.parse
import urllib.request
from datetime import date
from typing import Any

from app.schemas.common import ComponentHealth
from app.schemas.verification import WatchlistCategory, WatchlistMatch
from app.screening.names import compare_birth_date

ENTITY_URL = "https://www.opensanctions.org/entities/{}/"


def category_for(topics: list[str]) -> WatchlistCategory:
    if any(t.startswith("sanction") for t in topics):
        return "sanctions"
    if any(t.startswith(("role.pep", "role.rca")) for t in topics):
        return "pep"
    return "watchlist"


def parse_match_response(body: dict[str, Any], birth_date: date | None, query_key: str = "q") -> list[WatchlistMatch]:
    """Turn a ``/match`` response into matches, keeping only results the API marks as a match."""
    results = (body.get("responses") or {}).get(query_key, {}).get("results") or []
    matches = []
    for result in results:
        if not result.get("match"):
            continue
        props = result.get("properties") or {}
        birth_dates = [str(v) for v in props.get("birthDate") or []]
        dob_match = compare_birth_date(birth_date, birth_dates)
        if dob_match is False:
            continue
        matches.append(
            WatchlistMatch(
                list_name="OpenSanctions: " + ", ".join(result.get("datasets") or [])[:120],
                category=category_for([str(t) for t in props.get("topics") or []]),
                entry_id=str(result.get("id", "")),
                listed_name=str(result.get("caption", "")),
                matched_name=str(result.get("caption", "")),
                score=round(float(result.get("score") or 0.0), 4),
                birth_dates=birth_dates[:6],
                birth_date_match=dob_match,
                programs=[str(t) for t in props.get("topics") or []],
                url=ENTITY_URL.format(urllib.parse.quote(str(result.get("id", "")))),
            )
        )
    return matches


class OpenSanctionsProvider:
    name = "opensanctions-api"

    def __init__(self, api_key: str, base_url: str, dataset: str = "default", timeout: float = 8.0):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.dataset = dataset
        self.timeout = timeout

    @property
    def available(self) -> bool:
        return bool(self.api_key) and self.base_url.startswith("https://")

    @property
    def lists(self) -> list[str]:
        return [f"OpenSanctions ({self.dataset})"]

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.base_url}/match/{urllib.parse.quote(self.dataset)}?algorithm=best"
        request = urllib.request.Request(  # noqa: S310 - https enforced by ``available``
            url,
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={
                "Authorization": f"ApiKey {self.api_key}",
                "Content-Type": "application/json",
                "User-Agent": "kyc-sentinel",
            },
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:  # noqa: S310
            return json.loads(response.read().decode("utf-8"))

    async def screen(self, name: str, birth_date: date | None) -> list[WatchlistMatch]:
        properties: dict[str, list[str]] = {"name": [name]}
        if birth_date is not None:
            properties["birthDate"] = [birth_date.isoformat()]
        payload = {"queries": {"q": {"schema": "Person", "properties": properties}}}
        body = await asyncio.to_thread(self._post, payload)
        return parse_match_response(body, birth_date)

    def health(self) -> ComponentHealth:
        if not self.available:
            return ComponentHealth(name=self.name, available=False, detail="OPENSANCTIONS_API_KEY is not set")
        return ComponentHealth(name=self.name, available=True, detail=f"Hosted API, dataset '{self.dataset}'")
