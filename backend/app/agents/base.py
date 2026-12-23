"""Base classes giving every agent uniform timing, tracing and failure handling.

An agent never lets an exception escape into the graph: on failure it returns
its ``fallback`` result (marked as unavailable), the trace records the error,
and the decision agent routes the request to manual review.
"""

from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from datetime import UTC, datetime
from typing import Any

from app.agents.state import VerificationState
from app.schemas.verification import AgentTrace, CheckResult

logger = logging.getLogger(__name__)


def weighted_score(checks: list[CheckResult]) -> float:
    """Weighted pass-rate of the evaluated checks, discounted by coverage.

    Checks with ``passed=None`` (not evaluable) do not count as failures, but a
    result built on few evaluable checks is less trustworthy, so the score is
    scaled by ``0.5 + 0.5 * coverage``.
    """
    total_weight = sum(c.weight for c in checks)
    evaluated = [c for c in checks if c.passed is not None]
    eval_weight = sum(c.weight for c in evaluated)
    if not evaluated or total_weight == 0:
        return 0.0
    achieved = sum(c.weight * (c.score if c.score is not None else (1.0 if c.passed else 0.0)) for c in evaluated)
    coverage = eval_weight / total_weight
    return round((achieved / eval_weight) * (0.5 + 0.5 * coverage), 4)


def failed(checks: list[CheckResult], *codes: str) -> list[str]:
    return [c.code for c in checks if c.code in codes and c.passed is False]


def _trace(name: str, started: datetime, t0: float, status: str, summary: str) -> AgentTrace:
    return AgentTrace(
        agent=name,
        started_at=started,
        duration_ms=round((time.perf_counter() - t0) * 1000, 1),
        status=status,  # type: ignore[arg-type]
        summary=summary,
    )


class Agent(ABC):
    """Synchronous (CPU-bound) agent. LangGraph runs it in a worker thread."""

    name: str = "agent"

    def __call__(self, state: VerificationState) -> dict[str, Any]:
        started, t0 = datetime.now(UTC), time.perf_counter()
        try:
            update = self.run(state)
            status = "ok"
        except Exception as exc:
            logger.exception("%s failed", self.name)
            update = self.fallback(exc)
            status = "error"
        summary = update.pop("_summary", "")
        update["trace"] = [_trace(self.name, started, t0, status, summary)]
        return update

    @abstractmethod
    def run(self, state: VerificationState) -> dict[str, Any]: ...

    @abstractmethod
    def fallback(self, exc: Exception) -> dict[str, Any]: ...


class AsyncAgent(ABC):
    """Asynchronous agent for I/O-bound work (database lookups)."""

    name: str = "agent"

    async def __call__(self, state: VerificationState) -> dict[str, Any]:
        started, t0 = datetime.now(UTC), time.perf_counter()
        try:
            update = await self.run(state)
            status = "ok"
        except Exception as exc:
            logger.exception("%s failed", self.name)
            update = self.fallback(exc)
            status = "error"
        summary = update.pop("_summary", "")
        update["trace"] = [_trace(self.name, started, t0, status, summary)]
        return update

    @abstractmethod
    async def run(self, state: VerificationState) -> dict[str, Any]: ...

    @abstractmethod
    def fallback(self, exc: Exception) -> dict[str, Any]: ...
