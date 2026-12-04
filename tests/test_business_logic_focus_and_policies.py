from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.adapters.llm_gateway import GeminiLlmGateway, StructuredVoiceOutput, resolve_thinking_level
from app.db.models.enums import IntentType, LlmCallStatus, TaskPriority
from tests.conftest import FakeLlmGateway, register_and_auth


@pytest.mark.asyncio
async def test_notification_policies_silent_and_urgent_only(
    client: httpx.AsyncClient,
) -> None:
    _, headers = await register_and_auth(client, tz="Europe/Kyiv")

    # Fetch default active Work profile and switch policy to SILENT
    profiles = (await client.get("/api/v1/profiles", headers=headers)).json()
    work_id = profiles[0]["id"]
    await client.patch(
        f"/api/v1/profiles/{work_id}",
        headers=headers,
        json={"notification_policy": "silent"},
    )

    due = (datetime.now(UTC) + timedelta(hours=3)).isoformat()
    t_silent = await client.post(
        "/api/v1/tasks",
        headers=headers,
        json={"title": "Silent policy task", "priority": "urgent", "due_at": due},
    )
    assert t_silent.status_code == 201
    assert t_silent.json()["reminder_at"] is None

    # Create 2nd profile with URGENT_ONLY policy and activate it
    p_urgent = (
        await client.post(
            "/api/v1/profiles",
            headers=headers,
            json={
                "name": "Фокус",
                "color_hex": "#10B981",
                "physical_button_number": 2,
                "notification_policy": "urgent_only",
                "quiet_hours_start": "22:00:00",
                "quiet_hours_end": "08:00:00",
            },
        )
    ).json()
    await client.post(f"/api/v1/profiles/{p_urgent['id']}/activate", headers=headers)

    t_high = await client.post(
        "/api/v1/tasks",
        headers=headers,
        json={"title": "High in urgent_only", "priority": "high", "due_at": due},
    )
    assert t_high.status_code == 201
    assert t_high.json()["reminder_at"] is None

    kyiv = ZoneInfo("Europe/Kyiv")
    due_local = datetime(2026, 12, 10, 8, 30, tzinfo=kyiv)
    t_urgent = await client.post(
        "/api/v1/tasks",
        headers=headers,
        json={
            "title": "Urgent bypasses policy and quiet hours",
            "priority": "urgent",
            "due_at": due_local.isoformat(),
            "lead_time_minutes": 60,
        },
    )
    assert t_urgent.status_code == 201
    assert t_urgent.json()["reminder_at"] is not None
    rem_local = datetime.fromisoformat(t_urgent.json()["reminder_at"]).astimezone(kyiv)
    assert (rem_local.hour, rem_local.minute) == (7, 30)


@pytest.mark.asyncio
async def test_focus_queue_scoring_and_multimodal_delivery_routing(
    client: httpx.AsyncClient,
) -> None:
    _, headers = await register_and_auth(client, tz="UTC")
    profiles = (await client.get("/api/v1/profiles", headers=headers)).json()
    work_id = profiles[0]["id"]

    # Create 2nd inactive profile with SILENT policy to verify include_other_profiles & suppressed_silent
    study = (
        await client.post(
            "/api/v1/profiles",
            headers=headers,
            json={
                "name": "Навчання",
                "color_hex": "#8B5CF6",
                "physical_button_number": 2,
                "notification_policy": "silent",
            },
        )
    ).json()

    now = datetime.now(UTC)
    # 1. Low priority far future task
    t_low = (
        await client.post(
            "/api/v1/tasks",
            headers=headers,
            json={"title": "Low far task", "priority": "low", "due_at": (now + timedelta(days=5)).isoformat()},
        )
    ).json()
    # 2. High priority task due within 2 hours, in_progress with 1/2 subtasks completed
    t_high = (
        await client.post(
            "/api/v1/tasks",
            headers=headers,
            json={"title": "High due soon", "priority": "high", "due_at": (now + timedelta(hours=2)).isoformat()},
        )
    ).json()
    await client.patch(f"/api/v1/tasks/{t_high['id']}", headers=headers, json={"status": "in_progress"})
    s1 = (
        await client.post(
            f"/api/v1/tasks/{t_high['id']}/subtasks",
            headers=headers,
            json={"title": "Step 1"},
        )
    ).json()
    await client.post(
        f"/api/v1/tasks/{t_high['id']}/subtasks",
        headers=headers,
        json={"title": "Step 2"},
    )
    await client.patch(
        f"/api/v1/tasks/{t_high['id']}/subtasks/{s1['id']}",
        headers=headers,
        json={"is_completed": True},
    )
    # 3. Overdue urgent task (must rank #1!)
    t_overdue_urgent = (
        await client.post(
            "/api/v1/tasks",
            headers=headers,
            json={"title": "Overdue urgent task", "priority": "urgent", "due_at": (now - timedelta(hours=1)).isoformat()},
        )
    ).json()
    # 4. Task in inactive SILENT profile
    t_other = (
        await client.post(
            "/api/v1/tasks",
            headers=headers,
            json={"title": "Study reading", "profile_id": study["id"], "priority": "medium"},
        )
    ).json()

    # Pair ESP32 and emit presence_detected -> channel should be desk_and_mobile!
    pair_code = (
        await client.post(
            "/api/v1/devices/pairing-code",
            headers=headers,
            json={"device_name": "Focus Desk"},
        )
    ).json()["code"]
    pair = (
        await client.post(
            "/api/v1/devices/pair",
            json={"pairing_code": pair_code, "hardware_uid": "ESP32-FOCUS-01"},
        )
    ).json()
    dev_headers = {"Authorization": f"Bearer {pair['device_token']}"}
    await client.post(
        "/api/v1/events/context",
        headers=dev_headers,
        json={
            "event_id": str(uuid.uuid4()),
            "event_type": "context.presence_detected",
            "source": "device",
            "occurred_at": now.isoformat(),
            "sequence_number": 1,
            "payload": {},
        },
    )

    q1 = await client.get("/api/v1/tasks/focus", headers=headers)
    assert q1.status_code == 200
    d1 = q1.json()
    assert d1["active_profile_id"] == work_id
    assert d1["desk_user_present"] is True
    assert d1["total_open_tasks"] == 3
    ids1 = [item["task"]["id"] for item in d1["items"]]
    assert ids1 == [t_overdue_urgent["id"], t_high["id"], t_low["id"]]
    assert d1["items"][0]["is_overdue"] is True
    assert d1["items"][0]["delivery_channel"] == "desk_and_mobile"
    assert d1["items"][1]["focus_score"] > d1["items"][2]["focus_score"]

    # Now include other profiles and trigger BR-I-03 low-light absence on ESP32 -> mobile_only + suppressed_silent
    await client.post(
        "/api/v1/events/context",
        headers=dev_headers,
        json={
            "event_id": str(uuid.uuid4()),
            "event_type": "context.light_changed",
            "source": "device",
            "occurred_at": (now + timedelta(seconds=10)).isoformat(),
            "sequence_number": 2,
            "payload": {"lux": 5.0, "inactive_minutes": 15},
        },
    )
    q2 = await client.get(
        "/api/v1/tasks/focus",
        headers=headers,
        params={"include_other_profiles": True},
    )
    assert q2.status_code == 200
    d2 = q2.json()
    assert d2["desk_user_present"] is False
    assert d2["total_open_tasks"] == 4
    channels_by_id = {item["task"]["id"]: item["delivery_channel"] for item in d2["items"]}
    assert channels_by_id[t_overdue_urgent["id"]] == "mobile_only"
    assert channels_by_id[t_other["id"]] == "suppressed_silent"


@pytest.mark.asyncio
async def test_llm_gateway_model_failover_and_confidence_alias_normalization(
    client: httpx.AsyncClient,
    fake_llm: FakeLlmGateway,
) -> None:
    assert resolve_thinking_level("gemini-3.1-flash-lite") == "minimal"
    assert resolve_thinking_level("gemini-4-hydrogen") == "low"

    gw = GeminiLlmGateway(
        api_key="dummy-test-key",
        model_name="gemini-4-hydrogen",
        fallback_models=("gemini-3.1-flash-lite",),
    )
    attempted: list[str] = []

    def fake_invoke(model_name: str, _prompt_text: str, _timeout: float):
        attempted.append(model_name)
        if model_name == "gemini-4-hydrogen":
            raise RuntimeError("503 service_unavailable")
        return SimpleNamespace(
            output_text=(
                '{"intent_type":"create_task","title":"Test",'
                '"due_at_iso":"2026-12-05T08:00:00Z","priority":"high",'
                '"field_confidences":{"title":0.95,"due_at_iso":0.5}}'
            ),
            usage=SimpleNamespace(total_input_tokens=100, total_output_tokens=50),
        )

    gw._invoke_gemini_sync = fake_invoke  # type: ignore[method-assign]
    res = await gw.structure_voice_request(
        transcript="Завтра тест",
        current_datetime_utc=datetime.now(UTC),
        user_timezone="Europe/Kyiv",
        profile_names=["Робота"],
    )
    assert attempted == ["gemini-4-hydrogen", "gemini-3.1-flash-lite"]
    assert res.status == LlmCallStatus.SUCCESS
    assert res.model_name == "gemini-3.1-flash-lite"

    # Verify due_at_iso confidence alias maps cleanly to 'due_at' in IntentService + ProposalService
    _, headers = await register_and_auth(client)
    fake_llm.next_output = StructuredVoiceOutput(
        intent_type=IntentType.CREATE_TASK,
        title="Уточнити дедлайн",
        due_at_iso="2026-12-06T10:00:00+00:00",
        priority=TaskPriority.MEDIUM,
        field_confidences={"title": 0.96, "due_at_iso": 0.42},
    )
    voice = await client.post(
        "/api/v1/voice/structure",
        headers=headers,
        json={"transcript": "Уточнити дедлайн колись"},
    )
    assert voice.status_code == 201
    assert voice.json()["uncertain_fields"] == ["due_at"]
    prop_id = voice.json()["proposal"]["id"]

    # Overriding 'due_at' cleanly clears the uncertainty guard
    app = await client.post(
        f"/api/v1/proposals/{prop_id}/approve",
        headers=headers,
        json={"overrides": {"due_at": "2026-12-07T10:00:00+00:00"}},
    )
    assert app.status_code == 200
    assert app.json()["task"]["title"] == "Уточнити дедлайн"
