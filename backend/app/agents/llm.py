"""Optional LLM reviewer narrative using Claude (Anthropic Messages API).

Privacy by design: only *redacted* results are sent - check codes, pass/fail,
scores and fraud flag codes. Names, ID numbers, dates of birth and images never
leave the system.

The LLM explains the decision; it never makes or changes it.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Protocol

from app.core.config import Settings

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are a KYC compliance analyst assistant. You receive the redacted \
output of an automated identity-verification pipeline (document checks, face match, \
fraud signals) together with the decision the rule engine already made.

Write a short summary (3-5 sentences, plain text, no markdown) for the human reviewer:
- state the decision and the main reasons for it,
- point out the specific evidence the reviewer should look at first,
- if the case is in manual review, say what would resolve it.
Do not invent facts that are not in the data and do not change the decision."""


class Narrator(Protocol):
    @property
    def enabled(self) -> bool: ...

    async def summarize(self, payload: dict[str, Any]) -> str | None: ...


class DisabledNarrator:
    enabled = False

    async def summarize(self, payload: dict[str, Any]) -> str | None:
        return None


class ClaudeNarrator:
    """Writes reviewer summaries with Claude. Any failure falls back to the template."""

    enabled = True

    def __init__(self, settings: Settings):
        from anthropic import AsyncAnthropic

        # Credentials resolve from the environment: ANTHROPIC_API_KEY, or a
        # profile created with `ant auth login`.
        self._client = AsyncAnthropic(timeout=settings.llm_timeout_seconds, max_retries=1)
        self._model = settings.llm_model
        self._effort = settings.llm_effort
        self._timeout = settings.llm_timeout_seconds

    async def summarize(self, payload: dict[str, Any]) -> str | None:
        import anthropic

        try:
            response = await asyncio.wait_for(
                self._client.beta.messages.create(
                    model=self._model,
                    max_tokens=2000,
                    system=SYSTEM_PROMPT,
                    output_config={"effort": self._effort},
                    betas=["server-side-fallback-2026-07-01"],
                    fallbacks="default",
                    messages=[
                        {
                            "role": "user",
                            "content": "Verification result (JSON):\n" + json.dumps(payload, default=str),
                        }
                    ],
                ),
                timeout=self._timeout + 5,
            )
        except (anthropic.APIConnectionError, anthropic.RateLimitError, anthropic.APIStatusError) as exc:
            logger.warning("LLM summary unavailable: %s", exc)
            return None
        except TimeoutError:
            logger.warning("LLM summary timed out")
            return None

        if response.stop_reason == "refusal":
            logger.warning("LLM declined to summarise this verification")
            return None
        text = "".join(block.text for block in response.content if block.type == "text").strip()
        return text or None


def build_narrator(settings: Settings) -> Narrator:
    if not settings.llm_enabled:
        return DisabledNarrator()
    try:
        return ClaudeNarrator(settings)
    except Exception as exc:  # noqa: BLE001 - missing SDK or credentials
        logger.warning("LLM narrator disabled: %s", exc)
        return DisabledNarrator()
