from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from tests.conftest import register_and_auth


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
