"""End-to-end live verification against a running Uvicorn server and real PostgreSQL 16."""
from __future__ import annotations

import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime

import httpx


def wait_for_server(base_url: str, timeout: float = 15.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = httpx.get(f"{base_url}/api/v1/health/db", timeout=2.0)
            if r.status_code == 200 and r.json().get("connected"):
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.4)
    raise RuntimeError("Uvicorn server failed to become ready in time.")


def main() -> None:
    port = 8765
    base_url = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        wait_for_server(base_url)
        with httpx.Client(base_url=base_url, timeout=20.0) as client:
            # 1. Health & Swagger / OpenAPI
            health = client.get("/api/v1/health/db")
            assert health.status_code == 200 and health.json()["connected"] is True
            docs = client.get("/docs")
            assert docs.status_code == 200 and "Swagger UI" in docs.text
            spec = client.get("/openapi.json")
            assert spec.status_code == 200 and spec.json()["openapi"].startswith("3.1")

            # 2. Register user (auto-creates active profile #1)
            email = f"live_{uuid.uuid4().hex[:8]}@contexta.app"
            reg = client.post(
                "/api/v1/auth/register",
                json={
                    "email": email,
                    "password": "LiveVerifyPass2026!",
                    "full_name": "Live Verification User",
                    "locale": "uk",
                    "timezone": "Europe/Kyiv",
                },
            )
            assert reg.status_code == 201, reg.text
            headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

            # 3. Create 2nd profile mapped to button 2
            p2 = client.post(
                "/api/v1/profiles",
                headers=headers,
                json={"name": "Навчання", "color_hex": "#10B981", "physical_button_number": 2},
            )
            assert p2.status_code == 201
            study_id = p2.json()["id"]

            # 4. Pair ESP32 & verify BR-C-02 (403 on /tasks) + BR-A-02 (button 2 switches profile)
            code = client.post(
                "/api/v1/devices/pairing-code",
                headers=headers,
                json={"device_name": "Live ESP32"},
            ).json()["code"]
            pair = client.post(
                "/api/v1/devices/pair",
                json={"pairing_code": code, "hardware_uid": f"ESP32-LIVE-{uuid.uuid4().hex[:6]}"},
            )
            assert pair.status_code == 201
            dev_headers = {"Authorization": f"Bearer {pair.json()['device_token']}"}
            assert client.get("/api/v1/tasks", headers=dev_headers).status_code == 403

            evt_id = str(uuid.uuid4())
            evt1 = client.post(
                "/api/v1/events/context",
                headers=dev_headers,
                json={
                    "event_id": evt_id,
                    "event_type": "context.profile_switched",
                    "source": "device",
                    "occurred_at": datetime.now(UTC).isoformat(),
                    "sequence_number": 1,
                    "payload": {"button_number": 2},
                },
            )
            assert evt1.status_code == 201 and evt1.json()["active_profile_id"] == study_id

            # Duplicate over BLE -> 200 deduplicated
            evt2 = client.post(
                "/api/v1/events/context",
                headers=headers,
                json={
                    "event_id": evt_id,
                    "event_type": "context.profile_switched",
                    "source": "mobile",
                    "occurred_at": datetime.now(UTC).isoformat(),
                    "sequence_number": 1,
                    "payload": {"button_number": 2},
                },
            )
            assert evt2.status_code == 200 and evt2.json()["deduplicated"] is True

            # 5. Voice structuring (fallback mode when GEMINI_API_KEY empty) -> Pending proposal -> Approve -> Task created!
            voice = client.post(
                "/api/v1/voice/structure",
                headers=headers,
                json={"transcript": "Здати лабораторну роботу №2 у п'ятницю"},
            )
            assert voice.status_code == 201
            prop = voice.json()["proposal"]
            assert prop["status"] == "pending"
            assert client.get("/api/v1/tasks", headers=headers).json()["total"] == 0

            approved = client.post(
                f"/api/v1/proposals/{prop['id']}/approve",
                headers=headers,
                json={"confirmed_uncertain_fields": prop["uncertain_fields"]},
            )
            assert approved.status_code == 200
            assert approved.json()["proposal"]["status"] == "applied"
            assert approved.json()["task"]["profile_id"] == study_id

            # 5b. Context-aware Focus Queue & multimodal delivery routing
            focus = client.get("/api/v1/tasks/focus", headers=headers)
            assert focus.status_code == 200 and focus.json()["total_open_tasks"] == 1
            assert focus.json()["items"][0]["delivery_channel"] in ("desk_and_mobile", "mobile_only")

            # 6. GDPR export & clean deletion of temporary verification user
            export = client.get("/api/v1/users/me/export", headers=headers)
            assert export.status_code == 200 and len(export.json()["tasks"]) == 1
            assert client.delete("/api/v1/users/me", headers=headers).status_code == 204

        print("LIVE_SERVER_E2E_OK: Uvicorn + PostgreSQL 16 + Swagger/OpenAPI + Auth + ESP32 + Voice/Approval + GDPR verified!")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    main()
