from __future__ import annotations

import json
from datetime import datetime

PROMPT_VERSION = "voice_structurer_v1.0"

SYSTEM_INSTRUCTION = """You are Contexta's task intent structurer.
Convert the user's short transcribed voice command (Ukrainian or English) into a strict JSON object.
Rules:
1. Identify intent_type: create_task, update_task, reschedule_task, complete_task, delete_task, or switch_profile.
2. Resolve relative dates (e.g. "tomorrow", "завтра о 15:00", "next Friday") using current_datetime_utc and timezone, returning an ISO-8601 UTC timestamp in due_at_iso.
3. Choose profile_name ONLY from the provided profile_names list (or null if unmentioned).
4. Provide per-field confidence scores in field_confidences (0.0 to 1.0). If a date, profile, or task reference is ambiguous, assign confidence < 0.7 so the user can review it.
5. Never invent personal details not present in the transcript.
"""


def build_minimal_llm_payload(
    *,
    transcript: str,
    current_datetime_utc: datetime,
    user_timezone: str,
    profile_names: list[str],
) -> dict[str, object]:
    """Build BR-C-04 compliant payload containing ONLY transcript, date, timezone, and profile names."""
    return {
        "transcript": transcript.strip(),
        "current_datetime_utc": current_datetime_utc.isoformat(),
        "timezone": user_timezone,
        "profile_names": list(profile_names),
    }


def render_prompt_input(payload: dict[str, object]) -> str:
    return json.dumps(payload, ensure_ascii=False)
