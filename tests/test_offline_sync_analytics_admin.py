from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from sqlalchemy import update

from app.db.models.event import DomainEvent
from app.db.models.task import Task
from tests.conftest import promote_user_to_admin, register_and_auth


@pytest.mark.asyncio
async def test_offline_sync_chronological_and_conflict_proposal_bri02(
    client: httpx.AsyncClient,
) -> None:
    _, headers = await register_and_auth(client)

    # Create task (v1)
    task = (
        await client.post(
            "/api/v1/tasks",
            headers=headers,
            json={
                "title": "Submit lab",
                "due_at": "2026-12-10T10:00:00+00:00",
            },
        )
    ).json()
    task_id = task["id"]

    # Web client edits due_at -> version becomes 2
    await client.patch(
        f"/api/v1/tasks/{task_id}",
        headers=headers,
        json={"due_at": "2026-12-12T10:00:00+00:00"},
    )

    # Offline phone sends outbox: (1) new offline task created, (2) edit to task_id based on stale v1!
    offline_new_id = str(uuid.uuid4())
    t0 = datetime.now(UTC) - timedelta(minutes=5)
    t1 = datetime.now(UTC) - timedelta(minutes=2)

    sync_resp = await client.post(
        "/api/v1/sync/outbox",
        headers=headers,
        json={
            "operations": [
                {
                    "operation_id": str(uuid.uuid4()),
                    "intent_type": "update_task",
                    "task_id": task_id,
                    "base_version": 1,
                    "payload": {"due_at": "2026-12-11T10:00:00+00:00"},
                    "client_timestamp": t1.isoformat(),
                    "client_sequence": 2,
                },
                {
                    "operation_id": str(uuid.uuid4()),
                    "intent_type": "create_task",
                    "task_id": offline_new_id,
                    "payload": {"title": "Created in subway offline", "priority": "low"},
                    "client_timestamp": t0.isoformat(),
                    "client_sequence": 1,
                },
            ]
        },
    )
    assert sync_resp.status_code == 200
    data = sync_resp.json()
    assert data["processed"] == 2
    assert data["applied"] == 1
    assert data["conflicts"] == 1

    # Order verification (BR-A-03): t0 create ran first, t1 conflict ran second
    assert data["results"][0]["status"] == "applied"
    assert data["results"][0]["task_id"] == offline_new_id
    assert data["results"][1]["status"] == "conflict_proposal_created"
    conflict_prop_id = data["results"][1]["proposal_id"]

    # Server task was NOT overwritten (still 2026-12-12, version 2)!
    srv_task = (await client.get(f"/api/v1/tasks/{task_id}", headers=headers)).json()
    assert srv_task["version"] == 2
    assert srv_task["due_at"].startswith("2026-12-12")

    # Conflict proposal holds both server previous_payload and offline proposed_payload (BR-I-02)
    prop = (await client.get(f"/api/v1/proposals/{conflict_prop_id}", headers=headers)).json()
    assert prop["source"] == "sync"
    assert prop["status"] == "pending"
    assert prop["previous_payload"]["due_at"].startswith("2026-12-12")
    assert prop["proposed_payload"]["due_at"].startswith("2026-12-11")


@pytest.mark.asyncio
async def test_analytics_brcomp02_and_brcomp03_exact_formulas(
    client: httpx.AsyncClient,
    test_app,
) -> None:
    _, headers = await register_and_auth(client)
    today = datetime.now(UTC).date()
    day_mid = datetime.combine(today, datetime.min.time(), tzinfo=UTC) + timedelta(hours=12)

    # Create 4 tasks WITH deadlines (3 completed on time, 1 completed late) + 2 tasks WITHOUT deadlines
    # Expected BR-COMP-03: 3 / 4 * 100% = 75.00% (undated tasks excluded from denominator!)
    for idx in range(4):
        t = (
            await client.post(
                "/api/v1/tasks",
                headers=headers,
                json={"title": f"Due task {idx}", "due_at": (day_mid + timedelta(hours=2)).isoformat()},
            )
        ).json()
        await client.post(f"/api/v1/tasks/{t['id']}/complete", headers=headers)
        # Set exact completed_at so 3 are before due_at and 1 is after due_at
        comp_time = (
            day_mid + timedelta(hours=1) if idx < 3 else day_mid + timedelta(hours=3)
        )
        async with test_app.state.session_factory() as session:
            await session.execute(
                update(Task).where(Task.id == uuid.UUID(t["id"])).values(completed_at=comp_time)
            )
            await session.commit()

    # 2 tasks without due_at (must NOT affect denominator!)
    for idx in range(2):
        t = (
            await client.post(
                "/api/v1/tasks",
                headers=headers,
                json={"title": f"Undated task {idx}"},
            )
        ).json()
        await client.post(f"/api/v1/tasks/{t['id']}/complete", headers=headers)

    # Recalculate daily aggregates
    calc = await client.post(
        "/api/v1/analytics/recalculate",
        headers=headers,
        json={"period_type": "daily", "period_start": today.isoformat()},
    )
    assert calc.status_code == 200
    aggregates = calc.json()
    total_agg = next(a for a in aggregates if a["profile_id"] is None)
    assert total_agg["tasks_with_deadline"] == 4
    assert total_agg["tasks_completed_on_time"] == 3
    assert float(total_agg["on_time_rate_pct"]) == 75.0
    assert total_agg["profile_duration_seconds"] >= 0

    # List endpoint returns persisted aggregates
    listed = await client.get(
        "/api/v1/analytics/aggregates",
        headers=headers,
        params={"period_type": "daily", "from_date": date.isoformat(today)},
    )
    assert listed.status_code == 200
    assert len(listed.json()) >= 2


@pytest.mark.asyncio
async def test_admin_privacy_isolation_device_blocking_and_archival(
    client: httpx.AsyncClient,
    test_app,
) -> None:
    user_data, user_headers = await register_and_auth(client, email="regular@contexta.app")
    admin_data, admin_headers = await register_and_auth(client, email="admin@contexta.app")
    await promote_user_to_admin(test_app, admin_data["user"]["id"])

    # Re-login admin so JWT carries role="admin"
    admin_login = await client.post(
        "/api/v1/auth/login",
        json={"email": "admin@contexta.app", "password": "StrongPass123!"},
    )
    admin_headers = {"Authorization": f"Bearer {admin_login.json()['access_token']}"}

    # Regular user cannot access admin panel -> 403
    forbidden = await client.get("/api/v1/admin/users", headers=user_headers)
    assert forbidden.status_code == 403
    assert forbidden.json()["error_code"] == "ADMIN_REQUIRED"

    # Regular user creates a private task and pairs an ESP32
    await client.post(
        "/api/v1/tasks",
        headers=user_headers,
        json={"title": "SUPER_PRIVATE_MEDICAL_NOTE"},
    )
    code = (
        await client.post(
            "/api/v1/devices/pairing-code",
            headers=user_headers,
            json={"device_name": "Compromised ESP32"},
        )
    ).json()["code"]
    pair = (
        await client.post(
            "/api/v1/devices/pair",
            json={"pairing_code": code, "hardware_uid": "ESP32-COMP-99"},
        )
    ).json()
    dev_id = pair["device"]["id"]
    dev_headers = {"Authorization": f"Bearer {pair['device_token']}"}

    # Admin inspects users -> strictly NO private task content exposed!
    users_resp = await client.get("/api/v1/admin/users", headers=admin_headers)
    assert users_resp.status_code == 200
    assert "SUPER_PRIVATE_MEDICAL_NOTE" not in users_resp.text
    assert users_resp.json()["total"] == 2

    # Admin upgrades regular user to Pro -> now can create > 2 profiles!
    tier_resp = await client.patch(
        f"/api/v1/admin/users/{user_data['user']['id']}/tier",
        headers=admin_headers,
        json={"subscription_tier": "pro"},
    )
    assert tier_resp.status_code == 200
    assert tier_resp.json()["subscription_tier"] == "pro"

    # Admin blocks compromised device -> device immediately rejected with 403
    block = await client.post(f"/api/v1/admin/devices/{dev_id}/block", headers=admin_headers)
    assert block.status_code == 200
    assert block.json()["status"] == "blocked"

    blocked_evt = await client.post(
        "/api/v1/events/context",
        headers=dev_headers,
        json={
            "event_id": str(uuid.uuid4()),
            "event_type": "context.profile_switched",
            "source": "device",
            "occurred_at": datetime.now(UTC).isoformat(),
            "payload": {"button_number": 1},
        },
    )
    assert blocked_evt.status_code == 403

    # Admin health & LLM usage BO-5 check
    health = await client.get("/api/v1/admin/health", headers=admin_headers)
    assert health.status_code == 200
    assert health.json()["database_connected"] is True

    llm_summary = await client.get("/api/v1/admin/llm-usage", headers=admin_headers)
    assert llm_summary.status_code == 200
    assert llm_summary.json()["within_bo5_budget"] is True

    # Age an event > 90 days and run archival (MF-7)
    async with test_app.state.session_factory() as session:
        await session.execute(
            update(DomainEvent).values(
                occurred_at=datetime.now(UTC) - timedelta(days=95)
            )
        )
        await session.commit()

    arch = await client.post("/api/v1/admin/events/archive", headers=admin_headers)
    assert arch.status_code == 200
    assert arch.json()["archived_events_count"] >= 1
