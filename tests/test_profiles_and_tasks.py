from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from tests.conftest import register_and_auth


@pytest.mark.asyncio
async def test_profiles_quota_brf02_and_brcomp01_quiet_hours_reminder(
    client: httpx.AsyncClient,
) -> None:
    _, headers = await register_and_auth(client, tz="Europe/Kyiv")

    # Initial profile exists (1/2 for Free tier)
    profiles = (await client.get("/api/v1/profiles", headers=headers)).json()
    assert len(profiles) == 1
    work_id = profiles[0]["id"]
    assert profiles[0]["is_active"] is True

    # Configure quiet hours 22:00 -> 08:00 on Work profile (BR-COMP-01 example from Vision & Scope!)
    upd_p = await client.patch(
        f"/api/v1/profiles/{work_id}",
        headers=headers,
        json={"quiet_hours_start": "22:00:00", "quiet_hours_end": "08:00:00"},
    )
    assert upd_p.status_code == 200

    # Create 2nd profile (allowed on Free tier: 2/2)
    p2 = await client.post(
        "/api/v1/profiles",
        headers=headers,
        json={"name": "Навчання", "color_hex": "#8B5CF6", "physical_button_number": 2},
    )
    assert p2.status_code == 201
    study_id = p2.json()["id"]

    # 3rd profile blocked on Free tier -> 429
    p3 = await client.post(
        "/api/v1/profiles",
        headers=headers,
        json={"name": "Фокус", "color_hex": "#EF4444", "physical_button_number": 3},
    )
    assert p3.status_code == 429
    assert p3.json()["error_code"] == "PROFILE_LIMIT_REACHED"

    # Cannot delete currently active profile (BR-F-02)
    del_active = await client.delete(f"/api/v1/profiles/{work_id}", headers=headers)
    assert del_active.status_code == 409

    # BR-COMP-01 exact PDF test: Due 08:30 Kyiv, lead 60m -> 07:30 falls in quiet hours (until 08:00) -> shifted to 08:00 Kyiv!
    kyiv = ZoneInfo("Europe/Kyiv")
    due_local = datetime(2026, 12, 10, 8, 30, tzinfo=kyiv)
    t_normal = await client.post(
        "/api/v1/tasks",
        headers=headers,
        json={
            "title": "Morning report",
            "priority": "high",
            "due_at": due_local.isoformat(),
            "lead_time_minutes": 60,
        },
    )
    assert t_normal.status_code == 201
    rem_normal = datetime.fromisoformat(t_normal.json()["reminder_at"]).astimezone(kyiv)
    assert (rem_normal.hour, rem_normal.minute) == (8, 0)

    # BR-COMP-01 exception: Urgent priority is NOT shifted by quiet hours -> stays 07:30 Kyiv!
    t_urgent = await client.post(
        "/api/v1/tasks",
        headers=headers,
        json={
            "title": "Critical incident call",
            "priority": "urgent",
            "due_at": due_local.isoformat(),
            "lead_time_minutes": 60,
        },
    )
    assert t_urgent.status_code == 201
    rem_urgent = datetime.fromisoformat(t_urgent.json()["reminder_at"]).astimezone(kyiv)
    assert (rem_urgent.hour, rem_urgent.minute) == (7, 30)

    # Activate Study profile -> Work deactivated, Study active (BR-F-02)
    act = await client.post(f"/api/v1/profiles/{study_id}/activate", headers=headers)
    assert act.status_code == 200
    assert act.json()["is_active"] is True

    # Cannot delete Work profile because it owns tasks (BR-F-01)
    del_with_tasks = await client.delete(f"/api/v1/profiles/{work_id}", headers=headers)
    assert del_with_tasks.status_code == 409
    assert del_with_tasks.json()["error_code"] == "PROFILE_HAS_TASKS"


@pytest.mark.asyncio
async def test_tasks_subtasks_etag_versioning_recurrence_and_soft_delete(
    client: httpx.AsyncClient,
) -> None:
    _, headers = await register_and_auth(client)

    due = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    create = await client.post(
        "/api/v1/tasks",
        headers=headers,
        json={
            "title": "Weekly standup prep",
            "due_at": due.isoformat(),
            "recurrence_rule": "FREQ=WEEKLY;COUNT=3",
        },
    )
    assert create.status_code == 201
    assert create.headers["etag"] == '"v1"'
    task_id = create.json()["id"]

    # Subtasks CRUD
    st1 = await client.post(
        f"/api/v1/tasks/{task_id}/subtasks",
        headers=headers,
        json={"title": "Review PRs"},
    )
    assert st1.status_code == 201
    st1_id = st1.json()["id"]

    st1_upd = await client.patch(
        f"/api/v1/tasks/{task_id}/subtasks/{st1_id}",
        headers=headers,
        json={"is_completed": True},
    )
    assert st1_upd.status_code == 200
    assert st1_upd.json()["is_completed"] is True

    # Update with matching If-Match header -> version 2
    patch_ok = await client.patch(
        f"/api/v1/tasks/{task_id}",
        headers={**headers, "If-Match": '"v1"'},
        json={"title": "Weekly standup prep (updated)"},
    )
    assert patch_ok.status_code == 200
    assert patch_ok.json()["version"] == 2
    assert patch_ok.headers["etag"] == '"v2"'

    # Stale version -> 409 Conflict
    patch_stale = await client.patch(
        f"/api/v1/tasks/{task_id}",
        headers={**headers, "If-Match": '"v1"'},
        json={"title": "Should fail"},
    )
    assert patch_stale.status_code == 409
    assert patch_stale.json()["error_code"] == "OPTIMISTIC_LOCK_CONFLICT"

    # Complete recurring task -> schedules next occurrence automatically!
    comp = await client.post(f"/api/v1/tasks/{task_id}/complete", headers=headers)
    assert comp.status_code == 200
    assert comp.json()["task"]["status"] == "done"
    next_task = comp.json()["next_recurring_task"]
    assert next_task is not None
    assert next_task["id"] != task_id
    assert next_task["status"] == "todo"

    # Soft delete next task -> 204 and hidden from GET /tasks
    d_resp = await client.delete(f"/api/v1/tasks/{next_task['id']}", headers=headers)
    assert d_resp.status_code == 204
    get_deleted = await client.get(f"/api/v1/tasks/{next_task['id']}", headers=headers)
    assert get_deleted.status_code == 404
