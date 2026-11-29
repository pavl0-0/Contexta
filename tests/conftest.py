from __future__ import annotations

import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import text

from app.adapters.google_oauth import GoogleIdentity
from app.adapters.llm_gateway import LlmStructuringResult, StructuredVoiceOutput
from app.adapters.prompts.voice_v1 import PROMPT_VERSION, build_minimal_llm_payload
from app.core.config import Settings
from app.db.models.enums import IntentType, LlmCallStatus, TaskPriority, UserRole
from app.db.uow import AsyncUnitOfWork
from app.main import create_app

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_DB_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://contexta:contexta_secret_2026@localhost:5439/contexta_test",
)


class FakeLlmGateway:
    """Deterministic LLM gateway for tests, capturing exact payload sent (BR-C-04 audit)."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.next_output: StructuredVoiceOutput | None = None
        self.raise_error: bool = False

    def reset(self) -> None:
        self.calls.clear()
        self.next_output = None
        self.raise_error = False

    async def structure_voice_request(
        self,
        *,
        transcript: str,
        current_datetime_utc: datetime,
        user_timezone: str,
        profile_names: list[str],
    ) -> LlmStructuringResult:
        payload = build_minimal_llm_payload(
            transcript=transcript,
            current_datetime_utc=current_datetime_utc,
            user_timezone=user_timezone,
            profile_names=profile_names,
        )
        self.calls.append(payload)
        if self.raise_error:
            from app.adapters.llm_gateway import build_fallback_result

            return build_fallback_result(
                transcript=transcript, model_name="gemini-4-hydrogen", payload_sent=payload
            )
        output = self.next_output or StructuredVoiceOutput(
            intent_type=IntentType.CREATE_TASK,
            title="Підготувати звіт",
            description="Згенеровано з голосового запиту",
            due_at_iso="2026-12-01T12:00:00+00:00",
            priority=TaskPriority.HIGH,
            profile_name=None,
            field_confidences={"title": 0.96, "due_at": 0.92, "priority": 0.88},
        )
        return LlmStructuringResult(
            output=output,
            provider="gemini",
            model_name="gemini-4-hydrogen",
            prompt_version=PROMPT_VERSION,
            status=LlmCallStatus.SUCCESS,
            input_tokens=140,
            output_tokens=85,
            latency_ms=420,
            estimated_cost_usd=Decimal("0.000072"),
            payload_sent=payload,
        )


class FakeGoogleVerifier:
    """Deterministic Google OAuth2 verifier for integration tests."""

    def __init__(self) -> None:
        self.tokens: dict[str, GoogleIdentity] = {
            "valid-google-token-1": GoogleIdentity(
                sub="google-sub-10001",
                email="google.user@example.com",
                full_name="Google Test User",
                email_verified=True,
            ),
        }

    async def verify_id_token(self, id_token: str) -> GoogleIdentity:
        from app.core.exceptions import AuthenticationError

        if id_token not in self.tokens:
            raise AuthenticationError("Invalid test Google token.")
        return self.tokens[id_token]


@pytest.fixture(scope="session", autouse=True)
def migrate_test_database() -> None:
    """Run Alembic migrations once on real PostgreSQL 16 test database before tests."""
    env = os.environ.copy()
    env["DATABASE_URL"] = TEST_DB_URL
    script = (
        "from alembic import command; from alembic.config import Config; "
        f"cfg = Config(r'{BACKEND_DIR / 'alembic.ini'}'); "
        f"cfg.set_main_option('sqlalchemy.url', '{TEST_DB_URL}'); "
        "command.upgrade(cfg, 'head')"
    )
    subprocess.run([sys.executable, "-c", script], check=True, cwd=str(BACKEND_DIR), env=env)


@pytest.fixture(scope="session")
def fake_llm() -> FakeLlmGateway:
    return FakeLlmGateway()


@pytest.fixture(scope="session")
def fake_google() -> FakeGoogleVerifier:
    return FakeGoogleVerifier()


@pytest_asyncio.fixture(scope="session")
async def test_app(fake_llm: FakeLlmGateway, fake_google: FakeGoogleVerifier):
    settings = Settings(
        app_env="test",
        database_url=TEST_DB_URL,
        test_database_url=TEST_DB_URL,
        jwt_secret_key="test-secret-key-at-least-thirty-two-bytes-long-2026",
    )
    app = create_app(
        settings=settings,
        database_url_override=TEST_DB_URL,
        llm_gateway=fake_llm,
        google_verifier=fake_google,
    )
    yield app
    await app.state.engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def clean_database(test_app, fake_llm: FakeLlmGateway) -> AsyncIterator[None]:
    """Ensure clean PostgreSQL 16 state before each test."""
    fake_llm.reset()
    async with test_app.state.session_factory() as session:
        await session.execute(
            text(
                "TRUNCATE TABLE admin_audit_logs, system_settings, llm_usage_logs, execution_aggregates, domain_events, "
                "change_proposals, intents, subtasks, tasks, profile_activity_intervals, "
                "context_profiles, desk_devices, device_pairing_codes, refresh_tokens, users "
                "RESTART IDENTITY CASCADE"
            )
        )
        await session.commit()
    yield


@pytest_asyncio.fixture
async def client(test_app) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=test_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac


async def register_and_auth(
    client: httpx.AsyncClient,
    *,
    email: str = "pavlo@contexta.app",
    password: str = "StrongPass123!",
    full_name: str = "Pavlo Zhuk",
    locale: str = "uk",
    tz: str = "Europe/Kyiv",
) -> tuple[dict[str, Any], dict[str, str]]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": password,
            "full_name": full_name,
            "locale": locale,
            "timezone": tz,
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    headers = {"Authorization": f"Bearer {data['access_token']}"}
    return data, headers


async def promote_user_to_admin(test_app, user_id: str) -> None:
    async with AsyncUnitOfWork(test_app.state.session_factory) as uow:
        user = await uow.users.get_by_id(uuid.UUID(user_id))
        assert user is not None
        user.role = UserRole.ADMIN
        await uow.commit()
