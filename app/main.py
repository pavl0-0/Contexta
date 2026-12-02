from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.adapters.event_publisher import EventPublisher, PostgresEventPublisher
from app.adapters.google_oauth import DefaultGoogleOAuthVerifier, GoogleOAuthVerifier
from app.adapters.llm_gateway import GeminiLlmGateway, LlmGateway
from app.api.v1.router import api_v1_router
from app.core.config import Settings, get_settings
from app.core.middleware import RequestContextMiddleware
from app.core.problem_details import register_exception_handlers
from app.db.session import create_db_engine, create_session_factory
from app.services.admin_service import AdminService
from app.services.analytics_service import AnalyticsService
from app.services.auth_service import AuthService
from app.services.device_service import DeviceService
from app.services.event_service import EventService
from app.services.focus_service import FocusService
from app.services.intent_service import IntentService
from app.services.maintenance_service import MaintenanceService
from app.services.profile_service import ProfileService
from app.services.proposal_service import ProposalService
from app.services.sync_service import SyncService
from app.services.system_settings_service import SystemSettingsService
from app.services.task_service import TaskService
from app.services.user_service import UserService

OPENAPI_DESCRIPTION = """
**Contexta REST API v1** — серверний прикладний програмний інтерфейс програмної системи
багатомодального керування особистими завданнями через мобільний інтерфейс ШІ та настільний
модуль контексту ESP32.

### Ключові архітектурні гарантії
- **Обов’язкове погодження змін (MF-5 / BR-C-01):** жодна зміна від ШІ, настільного пристрою чи
  конфлікту синхронізації не змінює таблицю завдань без явного виклику `POST /api/v1/proposals/{id}/approve`.
- **Ізоляція прав ESP32 (BR-C-02):** токен пристрою (`ctx_dev_...`) має область доступу виключно
  `context:write` і повертає `403 Forbidden` на будь-якому ендпоінті керування завданнями.
- **Ідемпотентність подій (BR-F-04):** кожна подія ідентифікується клієнтським UUIDv4, тому
  одночасна доставка по BLE і Wi-Fi записується рівно один раз.
- **Контроль версій (BR-A-01):** кожне завдання версіонується (`version`, заголовок `ETag`).
- **Обробка помилок:** стандарт **RFC 9457 Problem Details** (`application/problem+json`).
"""


def create_app(
    *,
    settings: Settings | None = None,
    database_url_override: str | None = None,
    llm_gateway: LlmGateway | None = None,
    google_verifier: GoogleOAuthVerifier | None = None,
    event_publisher: EventPublisher | None = None,
) -> FastAPI:
    cfg = settings or get_settings()
    engine = create_db_engine(cfg, url_override=database_url_override)
    session_factory = create_session_factory(engine)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await engine.dispose()

    app = FastAPI(
        title=cfg.app_name,
        version=cfg.app_version,
        description=OPENAPI_DESCRIPTION,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["ETag", "X-Request-ID", "X-Process-Time-Ms"],
    )

    # Wire adapters & domain services cleanly on app.state
    resolved_publisher = event_publisher or PostgresEventPublisher()
    resolved_llm = llm_gateway or GeminiLlmGateway(
        api_key=cfg.gemini_api_key,
        model_name=cfg.gemini_model,
        timeout_seconds=cfg.llm_timeout_seconds,
    )
    resolved_google = google_verifier or DefaultGoogleOAuthVerifier(cfg.google_client_id)

    system_settings_service = SystemSettingsService(cfg)
    task_service = TaskService(event_publisher=resolved_publisher)
    profile_service = ProfileService(
        settings=cfg,
        event_publisher=resolved_publisher,
        system_settings=system_settings_service,
    )
    proposal_service = ProposalService(
        settings=cfg,
        task_service=task_service,
        event_publisher=resolved_publisher,
        system_settings=system_settings_service,
    )
    intent_service = IntentService(
        settings=cfg,
        llm_gateway=resolved_llm,
        task_service=task_service,
        profile_service=profile_service,
        event_publisher=resolved_publisher,
        system_settings=system_settings_service,
    )
    analytics_service = AnalyticsService(settings=cfg, system_settings=system_settings_service)
    focus_service = FocusService()
    maintenance_service = MaintenanceService(
        analytics_service=analytics_service,
        event_publisher=resolved_publisher,
    )

    app.state.settings = cfg
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.system_settings_service = system_settings_service
    app.state.auth_service = AuthService(settings=cfg, google_verifier=resolved_google)
    app.state.user_service = UserService(settings=cfg, system_settings=system_settings_service)
    app.state.device_service = DeviceService(settings=cfg, system_settings=system_settings_service)
    app.state.profile_service = profile_service
    app.state.task_service = task_service
    app.state.focus_service = focus_service
    app.state.intent_service = intent_service
    app.state.proposal_service = proposal_service
    app.state.sync_service = SyncService(
        settings=cfg,
        task_service=task_service,
        event_publisher=resolved_publisher,
        system_settings=system_settings_service,
    )
    app.state.event_service = EventService(
        event_publisher=resolved_publisher, profile_service=profile_service
    )
    app.state.analytics_service = analytics_service
    app.state.maintenance_service = maintenance_service
    app.state.admin_service = AdminService(
        settings=cfg, system_settings=system_settings_service
    )

    register_exception_handlers(app)
    app.include_router(api_v1_router)
    return app


app = create_app()
