from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol

from pydantic import BaseModel, Field

from app.adapters.prompts.voice_v1 import (
    PROMPT_VERSION,
    SYSTEM_INSTRUCTION,
    build_minimal_llm_payload,
    render_prompt_input,
)
from app.db.models.enums import IntentType, LlmCallStatus, TaskPriority

logger = logging.getLogger(__name__)

_DEFAULT_FALLBACK_MODELS: tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.6-flash",
)

# Per Gemini thinking documentation, only Gemini 3.x lightweight/3.6 models accept "minimal";
# Gemini 4.x and 3.7/3.8 accept "low" for minimum thinking latency.
_MINIMAL_THINKING_MODELS: frozenset[str] = frozenset(
    {
        "gemini-3.1-flash-lite",
        "gemini-3.5-flash-lite",
        "gemini-3.6-flash",
        "gemini-3-flash-preview",
    }
)


def resolve_thinking_level(model_name: str) -> str:
    """Choose the lowest-latency valid thinking_level for structured intent extraction."""
    if model_name in _MINIMAL_THINKING_MODELS:
        return "minimal"
    return "low"


class StructuredVoiceOutput(BaseModel):
    """Strict Pydantic v2 JSON schema enforced on LLM output (MF-8, MF-9)."""

    intent_type: IntentType = Field(
        default=IntentType.CREATE_TASK,
        description="Recognised user intent.",
    )
    title: str | None = Field(
        default=None,
        max_length=255,
        description="Concise task title for creation or update.",
    )
    description: str | None = Field(default=None, description="Optional task details.")
    due_at_iso: str | None = Field(
        default=None,
        description="Resolved deadline in ISO-8601 format with timezone offset or Z.",
    )
    priority: TaskPriority | None = Field(
        default=None,
        description="Task priority: low, medium, high, or urgent.",
    )
    profile_name: str | None = Field(
        default=None,
        description="Matched profile name from provided profile_names list, or null.",
    )
    recurrence_rule: str | None = Field(
        default=None,
        description="Optional iCalendar RRULE string, e.g. FREQ=WEEKLY;BYDAY=MO.",
    )
    target_task_hint: str | None = Field(
        default=None,
        description="Title fragment referencing an existing task for update/reschedule/complete/delete.",
    )
    field_confidences: dict[str, float] = Field(
        default_factory=dict,
        description="Confidence score [0.0, 1.0] for each extracted field (BR-I-01).",
    )


@dataclass(frozen=True)
class LlmStructuringResult:
    output: StructuredVoiceOutput
    provider: str
    model_name: str
    prompt_version: str
    status: LlmCallStatus
    input_tokens: int
    output_tokens: int
    latency_ms: int
    estimated_cost_usd: Decimal
    payload_sent: dict[str, Any]


class LlmGateway(Protocol):
    """Abstraction layer for the external LLM provider (RI-4, MF-8, MF-9)."""

    async def structure_voice_request(
        self,
        *,
        transcript: str,
        current_datetime_utc: datetime,
        user_timezone: str,
        profile_names: list[str],
    ) -> LlmStructuringResult: ...


def build_fallback_result(
    *,
    transcript: str,
    model_name: str,
    payload_sent: dict[str, Any],
    latency_ms: int = 0,
) -> LlmStructuringResult:
    """Create a safe manual plain draft when LLM is unconfigured or unavailable (Section 3.1 MF-8)."""
    clean_title = transcript.strip()[:255] or "New voice task"
    return LlmStructuringResult(
        output=StructuredVoiceOutput(
            intent_type=IntentType.CREATE_TASK,
            title=clean_title,
            description=None,
            due_at_iso=None,
            priority=TaskPriority.MEDIUM,
            profile_name=None,
            recurrence_rule=None,
            target_task_hint=None,
            field_confidences={
                "title": 0.5,
                "due_at": 0.0,
                "priority": 0.5,
            },
        ),
        provider="fallback",
        model_name=model_name,
        prompt_version=PROMPT_VERSION,
        status=LlmCallStatus.FALLBACK,
        input_tokens=0,
        output_tokens=0,
        latency_ms=latency_ms,
        estimated_cost_usd=Decimal("0.000000"),
        payload_sent=payload_sent,
    )


def _extract_interaction_text(interaction: Any) -> str:
    text = getattr(interaction, "output_text", None)
    if isinstance(text, str) and text.strip():
        return text
    steps = getattr(interaction, "steps", None) or []
    parts: list[str] = []
    for step in steps:
        if getattr(step, "type", None) == "model_output":
            for item in getattr(step, "content", None) or []:
                if getattr(item, "type", None) == "text":
                    part = getattr(item, "text", None)
                    if isinstance(part, str):
                        parts.append(part)
    return "".join(parts)


class GeminiLlmGateway:
    """Google Gemini API gateway using google-genai Interactions API with strict JSON schema."""

    # Approximate blended pricing per 1M tokens for BO-5 cost telemetry estimation
    _INPUT_COST_PER_M = Decimal("0.15")
    _OUTPUT_COST_PER_M = Decimal("0.60")

    def __init__(
        self,
        *,
        api_key: str,
        model_name: str = "gemini-3.5-flash-lite",
        timeout_seconds: float = 10.0,
        fallback_models: Sequence[str] | None = None,
    ) -> None:
        self._api_key = api_key.strip()
        self._model_name = model_name
        self._timeout_seconds = timeout_seconds
        candidates = (
            [model_name, *fallback_models]
            if fallback_models is not None
            else [model_name, *_DEFAULT_FALLBACK_MODELS]
        )
        self._candidate_models: tuple[str, ...] = tuple(dict.fromkeys(c for c in candidates if c))
        self._client: Any | None = None

    def _get_client(self) -> Any:
        if self._client is None:
            from google import genai
            from google.genai import types

            # Disable SDK's slow internal backoff retries so transient 503/429s fail fast
            # into our explicit model fallback chain instead of timing out the request.
            self._client = genai.Client(
                api_key=self._api_key,
                http_options=types.HttpOptions(
                    retry_options=types.HttpRetryOptions(attempts=1),
                ),
            )
        return self._client

    async def structure_voice_request(
        self,
        *,
        transcript: str,
        current_datetime_utc: datetime,
        user_timezone: str,
        profile_names: list[str],
    ) -> LlmStructuringResult:
        # Strictly obey BR-C-04: send ONLY transcript, current date, timezone, and profile names.
        payload = build_minimal_llm_payload(
            transcript=transcript,
            current_datetime_utc=current_datetime_utc,
            user_timezone=user_timezone,
            profile_names=profile_names,
        )
        if not self._api_key:
            return build_fallback_result(
                transcript=transcript,
                model_name=self._model_name,
                payload_sent=payload,
            )

        started = time.perf_counter()
        deadline = started + self._timeout_seconds
        prompt_text = render_prompt_input(payload)
        total_candidates = len(self._candidate_models)

        for idx, candidate_model in enumerate(self._candidate_models):
            remaining = deadline - time.perf_counter()
            if remaining < 0.75:
                break
            is_last = idx == total_candidates - 1
            attempt_timeout = (
                remaining
                if is_last
                else min(remaining, max(4.5, self._timeout_seconds / max(1, total_candidates - idx)))
            )
            try:
                interaction = await asyncio.wait_for(
                    asyncio.to_thread(
                        self._invoke_gemini_sync, candidate_model, prompt_text, attempt_timeout
                    ),
                    timeout=attempt_timeout + 0.5,
                )
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                raw_json = _extract_interaction_text(interaction)
                structured = StructuredVoiceOutput.model_validate_json(raw_json)

                usage = getattr(interaction, "usage", None)
                in_tok = int(
                    getattr(usage, "total_input_tokens", 0)
                    or getattr(usage, "input_tokens", 0)
                    or 0
                )
                out_tok = int(
                    getattr(usage, "total_output_tokens", 0)
                    or getattr(usage, "output_tokens", 0)
                    or 0
                )
                cost = (
                    Decimal(in_tok) * self._INPUT_COST_PER_M
                    + Decimal(out_tok) * self._OUTPUT_COST_PER_M
                ) / Decimal(1_000_000)

                return LlmStructuringResult(
                    output=structured,
                    provider="gemini",
                    model_name=candidate_model,
                    prompt_version=PROMPT_VERSION,
                    status=LlmCallStatus.SUCCESS,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    latency_ms=elapsed_ms,
                    estimated_cost_usd=cost.quantize(Decimal("0.000001")),
                    payload_sent=payload,
                )
            except Exception as exc:
                logger.warning(
                    "Gemini Interactions call failed for model=%s (%s): %s",
                    candidate_model,
                    type(exc).__name__,
                    exc,
                )

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return build_fallback_result(
            transcript=transcript,
            model_name=self._model_name,
            payload_sent=payload,
            latency_ms=elapsed_ms,
        )

    def _invoke_gemini_sync(self, model_name: str, prompt_text: str, timeout: float) -> Any:
        client = self._get_client()
        return client.interactions.create(
            model=model_name,
            system_instruction=SYSTEM_INSTRUCTION,
            input=prompt_text,
            store=False,  # Privacy / GDPR: opt out of provider-side interaction storage
            timeout=timeout,
            generation_config={"thinking_level": resolve_thinking_level(model_name)},
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": StructuredVoiceOutput.model_json_schema(),
            },
        )
