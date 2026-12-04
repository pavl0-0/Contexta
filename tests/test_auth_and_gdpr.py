from __future__ import annotations

import httpx
import pytest

from tests.conftest import register_and_auth


@pytest.mark.asyncio
async def test_health_and_db_readiness(client: httpx.AsyncClient) -> None:
    r1 = await client.get("/api/v1/health")
    assert r1.status_code == 200
    assert r1.json()["status"] == "ok"
    assert "X-Request-ID" in r1.headers

    r2 = await client.get("/api/v1/health/db")
    assert r2.status_code == 200
    assert r2.json()["connected"] is True


@pytest.mark.asyncio
async def test_register_login_refresh_rotation_and_reuse_detection(
    client: httpx.AsyncClient,
) -> None:
    reg_data, headers = await register_and_auth(client)
    assert reg_data["user"]["email"] == "pavlo@contexta.app"
    assert reg_data["expires_in"] == 900  # 15 minutes (MF-1)

    # Duplicate email -> RFC 9457 409 Conflict
    dup = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "pavlo@contexta.app",
            "password": "AnotherPassword1!",
            "full_name": "Duplicate",
        },
    )
    assert dup.status_code == 409
    assert dup.headers["content-type"].startswith("application/problem+json")
    assert dup.json()["error_code"] == "EMAIL_ALREADY_REGISTERED"

    # Default active profile automatically provisioned (BR-F-02)
    me = await client.get("/api/v1/users/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["active_profile_id"] is not None
    assert me.json()["llm_monthly_limit"] == 30

    # Login with wrong password -> 401
    bad = await client.post(
        "/api/v1/auth/login",
        json={"email": "pavlo@contexta.app", "password": "WrongPassword"},
    )
    assert bad.status_code == 401

    # Refresh token rotation
    old_refresh = reg_data["refresh_token"]
    ref1 = await client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
    assert ref1.status_code == 200
    new_refresh = ref1.json()["refresh_token"]
    assert new_refresh != old_refresh

    # Reusing already-rotated refresh token triggers family revocation!
    reuse = await client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
    assert reuse.status_code == 401
    assert reuse.json()["error_code"] == "REFRESH_TOKEN_REUSE_DETECTED"

    # Now even the newer token from the compromised family is revoked
    after_reuse = await client.post("/api/v1/auth/refresh", json={"refresh_token": new_refresh})
    assert after_reuse.status_code == 401

    # Login again & logout-all
    login2 = await client.post(
        "/api/v1/auth/login",
        json={"email": "pavlo@contexta.app", "password": "StrongPass123!"},
    )
    assert login2.status_code == 200
    h2 = {"Authorization": f"Bearer {login2.json()['access_token']}"}
    out_all = await client.post("/api/v1/auth/logout-all", headers=h2)
    assert out_all.status_code == 200
    assert out_all.json()["revoked_sessions"] >= 1


@pytest.mark.asyncio
async def test_google_signin_and_gdpr_export_and_deletion(client: httpx.AsyncClient) -> None:
    # Sign in via Google OAuth2 (new user provisioned with default profile)
    g_resp = await client.post(
        "/api/v1/auth/google",
        json={"id_token": "valid-google-token-1", "locale": "en", "timezone": "Europe/Kyiv"},
    )
    assert g_resp.status_code == 200
    headers = {"Authorization": f"Bearer {g_resp.json()['access_token']}"}

    # Create a task and voice proposal to verify full export & GDPR cascade delete
    t_resp = await client.post(
        "/api/v1/tasks",
        headers=headers,
        json={"title": "Prepare quarterly report", "priority": "high"},
    )
    assert t_resp.status_code == 201

    v_resp = await client.post(
        "/api/v1/voice/structure",
        headers=headers,
        json={"transcript": "Call Oleh tomorrow at 15:00"},
    )
    assert v_resp.status_code == 201

    # Update retention policy to 0 -> scrubs raw_input transcripts (CR-6)
    upd = await client.patch(
        "/api/v1/users/me",
        headers=headers,
        json={"transcript_retention_days": 0, "locale": "uk"},
    )
    assert upd.status_code == 200
    assert upd.json()["transcript_retention_days"] == 0

    # Export all personal data (CR-6)
    exp = await client.get("/api/v1/users/me/export", headers=headers)
    assert exp.status_code == 200
    body = exp.json()
    assert body["user"]["email"] == "google.user@example.com"
    assert len(body["tasks"]) == 1
    assert len(body["change_proposals"]) == 1
    assert all(i["raw_input"] is None for i in body["intents"])

    # Full GDPR account deletion (must cleanly delete tasks despite tasks.profile_id RESTRICT!)
    delete_resp = await client.delete("/api/v1/users/me", headers=headers)
    assert delete_resp.status_code == 204

    # Subsequent access with old JWT fails because user no longer exists
    after = await client.get("/api/v1/users/me", headers=headers)
    assert after.status_code == 401
