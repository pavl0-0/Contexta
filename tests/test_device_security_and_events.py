from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from tests.conftest import register_and_auth


@pytest.mark.asyncio
async def test_esp32_pairing_scope_isolation_brc02_and_device_limit(
    client: httpx.AsyncClient,
) -> None:
    _, user_headers = await register_and_auth(client)

    # Create a task as user
    task_resp = await client.post(
        "/api/v1/tasks",
        headers=user_headers,
        json={"title": "Protected task"},
    )
    assert task_resp.status_code == 201
    task_id = task_resp.json()["id"]

    # Generate 6-digit pairing code and pair ESP32
    code_resp = await client.post(
        "/api/v1/devices/pairing-code",
        headers=user_headers,
        json={"device_name": "Home Desk ESP32"},
    )
    assert code_resp.status_code == 201
    pairing_code = code_resp.json()["code"]
    assert len(pairing_code) == 6 and pairing_code.isdigit()

    pair_resp = await client.post(
        "/api/v1/devices/pair",
        json={
            "pairing_code": pairing_code,
            "hardware_uid": "ESP32-AA:BB:CC:00:01",
            "firmware_version": "1.0.2",
        },
    )
    assert pair_resp.status_code == 201
    device_token = pair_resp.json()["device_token"]
    assert device_token.startswith("ctx_dev_")
    assert pair_resp.json()["scope"] == "context:write"
    dev_headers = {"Authorization": f"Bearer {device_token}"}

    # BR-C-02: Compromised ESP32 tries to DELETE /tasks/{id}, GET /tasks, POST /tasks -> MUST return 403 Forbidden!
    for method, path in [
        ("DELETE", f"/api/v1/tasks/{task_id}"),
        ("GET", "/api/v1/tasks"),
        ("POST", "/api/v1/tasks"),
        ("GET", "/api/v1/proposals"),
        ("GET", "/api/v1/users/me"),
    ]:
        resp = await client.request(method, path, headers=dev_headers, json={"title": "Hacked"})
        assert resp.status_code == 403, f"Expected 403 for {method} {path}, got {resp.status_code}"
        assert resp.json()["error_code"] == "INSUFFICIENT_TOKEN_SCOPE"

    # Pairing code is single-use
    reuse_code = await client.post(
        "/api/v1/devices/pair",
        json={"pairing_code": pairing_code, "hardware_uid": "ESP32-OTHER"},
    )
    assert reuse_code.status_code == 401

    # Max 3 devices per user (Section 3.3)
    for idx in (2, 3):
        c = (
            await client.post(
                "/api/v1/devices/pairing-code",
                headers=user_headers,
                json={"device_name": f"Desk #{idx}"},
            )
        ).json()["code"]
        p = await client.post(
            "/api/v1/devices/pair",
            json={"pairing_code": c, "hardware_uid": f"ESP32-AA:BB:CC:00:0{idx}"},
        )
        assert p.status_code == 201

    fourth_code = await client.post(
        "/api/v1/devices/pairing-code",
        headers=user_headers,
        json={"device_name": "Desk #4"},
    )
    assert fourth_code.status_code == 429
    assert fourth_code.json()["error_code"] == "MAX_DEVICES_REACHED"


@pytest.mark.asyncio
async def test_dual_channel_deduplication_profile_switch_batch_and_light_inference(
    client: httpx.AsyncClient,
) -> None:
    _, user_headers = await register_and_auth(client)

    # Create second profile ("Навчання") mapped to button 2
    prof2_resp = await client.post(
        "/api/v1/profiles",
        headers=user_headers,
        json={
            "name": "Навчання",
            "color_hex": "#10B981",
            "physical_button_number": 2,
            "notification_policy": "urgent_only",
        },
    )
    assert prof2_resp.status_code == 201
    prof2_id = prof2_resp.json()["id"]

    # Pair ESP32
    code = (
        await client.post(
            "/api/v1/devices/pairing-code",
            headers=user_headers,
            json={"device_name": "Study Desk"},
        )
    ).json()["code"]
    pair = (
        await client.post(
            "/api/v1/devices/pair",
            json={"pairing_code": code, "hardware_uid": "ESP32-STUDY-01"},
        )
    ).json()
    dev_id = pair["device"]["id"]
    dev_headers = {"Authorization": f"Bearer {pair['device_token']}"}

    # BR-A-02 + BR-F-04: Button 2 pressed on ESP32 -> sent over Wi-Fi (device token) AND BLE (user token) with same UUID!
    event_uuid = str(uuid.uuid4())
    occurred = datetime.now(UTC).isoformat()
    wifi_resp = await client.post(
        "/api/v1/events/context",
        headers=dev_headers,
        json={
            "event_id": event_uuid,
            "event_type": "context.profile_switched",
            "source": "device",
            "occurred_at": occurred,
            "sequence_number": 10,
            "payload": {"button_number": 2},
        },
    )
    assert wifi_resp.status_code == 201
    assert wifi_resp.json()["deduplicated"] is False
    assert wifi_resp.json()["active_profile_id"] == prof2_id

    # Duplicate delivery via phone BLE with SAME event_id -> 200 OK & deduplicated=True
    ble_resp = await client.post(
        "/api/v1/events/context",
        headers=user_headers,
        json={
            "event_id": event_uuid,
            "event_type": "context.profile_switched",
            "source": "mobile",
            "occurred_at": occurred,
            "sequence_number": 10,
            "payload": {"button_number": 2},
        },
    )
    assert ble_resp.status_code == 200
    assert ble_resp.json()["deduplicated"] is True

    # BR-I-03: Low light (< 30 lux) + inactivity >= 10 min -> infers user absent & emits presence_lost
    light_resp = await client.post(
        "/api/v1/events/context",
        headers=dev_headers,
        json={
            "event_id": str(uuid.uuid4()),
            "event_type": "context.light_changed",
            "source": "device",
            "occurred_at": (datetime.now(UTC) + timedelta(seconds=5)).isoformat(),
            "sequence_number": 11,
            "payload": {"lux": 12.5, "inactive_minutes": 11},
        },
    )
    assert light_resp.status_code == 201
    assert light_resp.json()["presence_inferred"] is False

    # MF-20 + BR-A-03: Batch upload out-of-order (seq 13 before seq 12) -> processed in sequence order!
    t1 = datetime.now(UTC) + timedelta(seconds=20)
    t2 = datetime.now(UTC) + timedelta(seconds=30)
    batch_resp = await client.post(
        "/api/v1/events/context/batch",
        headers=dev_headers,
        json={
            "events": [
                {
                    "event_id": str(uuid.uuid4()),
                    "event_type": "context.profile_switched",
                    "source": "device",
                    "occurred_at": t2.isoformat(),
                    "sequence_number": 13,
                    "payload": {"button_number": 1},
                },
                {
                    "event_id": str(uuid.uuid4()),
                    "event_type": "context.profile_switched",
                    "source": "device",
                    "occurred_at": t1.isoformat(),
                    "sequence_number": 12,
                    "payload": {"button_number": 2},
                },
                {
                    "event_id": event_uuid,  # duplicate already ingested!
                    "event_type": "context.profile_switched",
                    "source": "device",
                    "occurred_at": occurred,
                    "sequence_number": 10,
                    "payload": {"button_number": 2},
                },
            ]
        },
    )
    assert batch_resp.status_code == 200
    assert batch_resp.json()["newly_stored"] == 2
    assert batch_resp.json()["deduplicated"] == 1
    # Last in sequence (seq 13 -> button 1) should be active!
    profiles = (await client.get("/api/v1/profiles", headers=user_headers)).json()
    active_profiles = [p for p in profiles if p["is_active"]]
    assert len(active_profiles) == 1
    assert active_profiles[0]["physical_button_number"] == 1

    # Revoke device -> further context events rejected with 403
    rev = await client.post(f"/api/v1/devices/{dev_id}/revoke", headers=user_headers)
    assert rev.status_code == 200
    after_rev = await client.post(
        "/api/v1/events/context",
        headers=dev_headers,
        json={
            "event_id": str(uuid.uuid4()),
            "event_type": "context.presence_detected",
            "source": "device",
            "occurred_at": datetime.now(UTC).isoformat(),
            "payload": {},
        },
    )
    assert after_rev.status_code == 403
