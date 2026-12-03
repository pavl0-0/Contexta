from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import update

from app.adapters.llm_gateway import StructuredVoiceOutput
from app.db.models.enums import IntentType, TaskPriority
from app.db.models.proposal import ChangeProposal
from tests.conftest import FakeLlmGateway, promote_user_to_admin, register_and_auth


async def _create_admin_and_user(client: httpx.AsyncClient, test_app):
    user_data, user_headers = await register_and_auth(client, email="user@contexta.app")
    admin_data, _ = await register_and_auth(client, email="admin@contexta.app")
    await promote_user_to_admin(test_app, admin_data["user"]["id"])
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": "admin@contexta.app", "password": "StrongPass123!"},
    )
    assert login.status_code == 200
    admin_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    return user_data, user_headers, admin_data, admin_headers


@pytest.mark.asyncio
async def test_admin_dynamic_system_settings_affect_runtime_business_rules(
    client: httpx.AsyncClient,
    test_app,
    fake_llm: FakeLlmGateway,
) -> None:
    _, user_headers, admin_data, admin_headers = await _create_admin_and_user(client, test_app)

    # Non-admin blocked -> 403
    assert (await client.get("/api/v1/admin/settings", headers=user_headers)).status_code == 403

    # List default settings
    settings_resp = await client.get("/api/v1/admin/settings", headers=admin_headers)
    assert settings_resp.status_code == 200
    by_key = {s["key"]: s for s in settings_resp.json()}
    assert by_key["free_max_profiles"]["value"] == 2
    assert by_key["free_max_profiles"]["is_overridden"] is False

    # Out-of-bounds or invalid type -> 422; unknown key -> 404
    bad_val = await client.patch(
        "/api/v1/admin/settings/free_max_profiles",
        headers=admin_headers,
        json={"value": 999},
    )
    assert bad_val.status_code == 422
    assert (
        await client.patch(
            "/api/v1/admin/settings/free_max_profiles",
            headers=admin_headers,
            json={"value": True},
        )
    ).status_code == 422
    assert (
        await client.patch(
            "/api/v1/admin/settings/unknown_key",
            headers=admin_headers,
            json={"value": 10},
        )
    ).status_code == 404

    # Raise free_max_profiles from 2 -> 3 at runtime
    upd = await client.patch(
        "/api/v1/admin/settings/free_max_profiles",
        headers=admin_headers,
        json={"value": 3, "reason": "Promo week limit increase"},
    )
    assert upd.status_code == 200
    assert upd.json()["value"] == 3
    assert upd.json()["is_overridden"] is True

    # Regular user can now create 3 profiles total (default + 2 new), 4th blocked at 429
    for idx, name in enumerate(("Навчання", "Спорт"), start=2):
        r = await client.post(
            "/api/v1/profiles",
            headers=user_headers,
            json={"name": name, "color_hex": "#10B981", "physical_button_number": idx},
        )
        assert r.status_code == 201
    fourth = await client.post(
        "/api/v1/profiles",
        headers=user_headers,
        json={"name": "Дім", "color_hex": "#F59E0B", "physical_button_number": 4},
    )
    assert fourth.status_code == 429

    # Raise llm_confidence_threshold from 0.7 -> 0.85 and verify voice draft flags priority=0.80 as uncertain!
    await client.patch(
        "/api/v1/admin/settings/llm_confidence_threshold",
        headers=admin_headers,
        json={"value": 0.85, "reason": "Stricter BR-I-01 quality gate"},
    )
    fake_llm.next_output = StructuredVoiceOutput(
        intent_type=IntentType.CREATE_TASK,
        title="Перевірити аудит",
        priority=TaskPriority.HIGH,
        field_confidences={"title": 0.95, "priority": 0.8},
    )
    voice = await client.post(
        "/api/v1/voice/structure",
        headers=user_headers,
        json={"transcript": "Перевірити аудит"},
    )
    assert voice.status_code == 201
    assert voice.json()["uncertain_fields"] == ["priority"]

    # Verify audit log captured setting updates cleanly
    audit = await client.get(
        "/api/v1/admin/audit-logs",
        headers=admin_headers,
        params={"action": "system.setting_updated"},
    )
    assert audit.status_code == 200
    assert audit.json()["total"] == 2
    assert audit.json()["items"][0]["admin_user_id"] == admin_data["user"]["id"]


@pytest.mark.asyncio
async def test_admin_rbac_force_logout_device_unblock_monitoring_and_maintenance(
    client: httpx.AsyncClient,
    test_app,
) -> None:
    user_data, user_headers, admin_data, admin_headers = await _create_admin_and_user(client, test_app)
    uid = user_data["user"]["id"]
    aid = admin_data["user"]["id"]

    # 1. Self-demotion & last-admin guards -> 409
    self_demote = await client.patch(
        f"/api/v1/admin/users/{aid}/role",
        headers=admin_headers,
        json={"role": "user"},
    )
    assert self_demote.status_code == 409
    assert self_demote.json()["error_code"] == "SELF_ROLE_CHANGE_FORBIDDEN"

    # Promote regular user to admin -> 2nd admin exists; cannot still self-demote admin themselves,
    # but admin CAN demote user back to user while keeping 1 active admin
    promo = await client.patch(
        f"/api/v1/admin/users/{uid}/role",
        headers=admin_headers,
        json={"role": "admin", "reason": "Temporary ops duty"},
    )
    assert promo.status_code == 200
    assert promo.json()["role"] == "admin"

    demote_user = await client.patch(
        f"/api/v1/admin/users/{uid}/role",
        headers=admin_headers,
        json={"role": "user", "reason": "Duty finished"},
    )
    assert demote_user.status_code == 200
    assert demote_user.json()["role"] == "user"

    # 2. Force logout revokes refresh token
    force = await client.post(
        f"/api/v1/admin/users/{uid}/force-logout",
        headers=admin_headers,
        json={"reason": "Lost phone"},
    )
    assert force.status_code == 200
    assert force.json()["revoked_sessions"] >= 1
    refresh_attempt = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": user_data["refresh_token"]},
    )
    assert refresh_attempt.status_code == 401

    # 3. Block & unblock ESP32 device, plus 409 on unblocking a revoked device
    code = (
        await client.post(
            "/api/v1/devices/pairing-code",
            headers=user_headers,
            json={"device_name": "Ops ESP32"},
        )
    ).json()["code"]
    pair = (
        await client.post(
            "/api/v1/devices/pair",
            json={"pairing_code": code, "hardware_uid": "ESP32-OPS-01"},
        )
    ).json()
    dev_id = pair["device"]["id"]

    await client.post(f"/api/v1/admin/devices/{dev_id}/block", headers=admin_headers)
    unblk = await client.post(
        f"/api/v1/admin/devices/{dev_id}/unblock",
        headers=admin_headers,
        json={"reason": "False alarm"},
    )
    assert unblk.status_code == 200
    assert unblk.json()["status"] == "active"

    # User revokes own device -> admin unblock must fail with 409
    await client.post(f"/api/v1/devices/{dev_id}/revoke", headers=user_headers)
    unblk_revoked = await client.post(
        f"/api/v1/admin/devices/{dev_id}/unblock", headers=admin_headers
    )
    assert unblk_revoked.status_code == 409
    assert unblk_revoked.json()["error_code"] == "DEVICE_REVOKED_REPAIR_REQUIRED"

    # 4. Private task + voice proposal + zero-retention scrubbing + maintenance run
    await client.post(
        "/api/v1/tasks",
        headers=user_headers,
        json={"title": "CONFIDENTIAL_SALARY_PLAN"},
    )
    voice = await client.post(
        "/api/v1/voice/structure",
        headers=user_headers,
        json={"transcript": "SECRET_VOICE_TRANSCRIPT_999"},
    )
    assert voice.status_code == 201
    prop_id = voice.json()["proposal"]["id"]

    # Age proposal > 24h & set retention_days=0 on user so maintenance expires + scrubs it
    await client.patch(
        "/api/v1/users/me",
        headers=user_headers,
        json={"transcript_retention_days": 0},
    )
    async with test_app.state.session_factory() as session:
        await session.execute(
            update(ChangeProposal)
            .where(ChangeProposal.id == uuid.UUID(prop_id))
            .values(expires_at=datetime.now(UTC) - timedelta(hours=1))
        )
        await session.commit()

    maint = await client.post(
        "/api/v1/admin/maintenance/run",
        headers=admin_headers,
        json={"jobs": ["all"]},
    )
    assert maint.status_code == 200
    mdata = maint.json()
    assert mdata["expired_proposals_count"] >= 1
    assert mdata["scrubbed_proposals_count"] >= 1
    assert mdata["recalculated_users_count"] == 2

    # Verify activity & llm-logs endpoints expose telemetry with zero private text leakage
    activity = await client.get("/api/v1/admin/activity", headers=admin_headers)
    assert activity.status_code == 200
    assert activity.json()["total_events"] >= 1
    assert "CONFIDENTIAL_SALARY_PLAN" not in activity.text
    assert "SECRET_VOICE_TRANSCRIPT_999" not in activity.text

    llm_logs = await client.get("/api/v1/admin/llm-logs", headers=admin_headers)
    assert llm_logs.status_code == 200
    assert llm_logs.json()["total"] == 1
    assert "SECRET_VOICE_TRANSCRIPT_999" not in llm_logs.text
