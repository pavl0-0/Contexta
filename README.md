# Contexta Backend

Backend API service for **Contexta**, a multimodal personal task management and physical-workspace awareness platform built with **FastAPI**, **PostgreSQL 16**, **SQLAlchemy 2.0 (async)**, **Alembic**, **Pydantic v2**, and **Google Gemini API**.

## Key Capabilities

- **Authentication & Privacy (GDPR):** Email/password registration with Argon2id hashing, Google OAuth 2.0 exchange, JWT access/refresh token rotation (`jti` revocation), profile update, JSON data export, and full account deletion.
- **IoT Workspace Presence (ESP32):** Device pairing via short-lived codes, per-device HMAC-SHA256 signature + nonce anti-replay verification, tactile button presses, and rotary/focus telemetry events.
- **Context Profiles & Task Engine:** Multi-profile workspace state (`work`, `study`, `personal`, `rest`), tasks, subtasks, `NotificationPolicy` rules (`silent`, `normal`, `urgent_only`), timezone-aware quiet-hours calculation with `urgent` override, and deterministic priority/context **Focus Queue** routing (`GET /api/v1/tasks/focus`).
- **Multimodal AI & Human-in-the-Loop Approval:** Voice/text/event structuring into `Intent` and `ChangeProposal` records via Gemini gateway with confidence thresholds, TTL expiration, atomic apply (`approve`), `reject`, and explicit `edit-and-approve` workflow.
- **Offline Synchronization & Analytics:** Idempotent delta upload (`client_mutation_id`), Last-Write-Wins (LWW) server/client conflict resolution, daily focus aggregates, and AI token/cost analytics.
- **System Administration & Audit Governance:** RBAC role management with self-demotion and last-admin protection, forced token revocation (`force-logout`), device block/unblock controls, runtime `system_settings` registry, non-private operational activity telemetry, LLM cost logs, immutable `admin_audit_logs`, and idempotent maintenance jobs.

## Project Layout

```text
contexta-server/
├── alembic/                 # Alembic environment & database migrations (0001, 0002)
├── app/
│   ├── adapters/            # Gemini LLM gateway, Google OAuth, event publisher
│   ├── api/                 # FastAPI dependencies and REST API v1 routers
│   ├── core/                # Configuration, security, RFC 7807 Problem Details, middleware
│   ├── db/                  # Async SQLAlchemy 2.0 models (15 tables), repositories (10), UoW
│   ├── schemas/             # Pydantic v2 request/response schemas
│   └── services/            # Domain business logic, focus routing, settings & admin services
├── docker/                  # PostgreSQL test database bootstrap SQL
├── docs/
│   ├── api/                 # Exported OpenAPI 3.1 contract (YAML/JSON) & endpoint guide
│   └── diagrams/            # System architecture, ER, use-case, activity & sequence diagrams (.drawio/.png)
├── scripts/                 # OpenAPI exporter & live end-to-end verification script
├── tests/                   # PostgreSQL integration test suite (pytest-asyncio)
├── Dockerfile
├── docker-compose.yml
└── pyproject.toml
```

## Quick Start (Docker Compose)

1. Copy `.env.example` to `.env` and configure secrets and database credentials:
   ```bash
   cp .env.example .env
   ```
2. Start PostgreSQL 16 and the API container:
   ```bash
   docker compose up -d --build
   ```
3. Run database migrations and open Swagger UI at `http://127.0.0.1:8001/docs`:
   ```bash
   docker compose exec api alembic upgrade head
   ```

## Local Development & Verification

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -e .[dev]
docker compose up -d postgres
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8001 --reload
```

### Tests, Linting & OpenAPI Contract

```powershell
.\.venv\Scripts\ruff.exe check app tests scripts
.\.venv\Scripts\pytest.exe -v --cov=app --cov-report=term-missing
.\.venv\Scripts\python.exe scripts/export_openapi.py --validate
.\.venv\Scripts\python.exe scripts/verify_live_server.py
```
