from __future__ import annotations

from types import TracebackType

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.repositories.admin_repo import AdminRepository
from app.db.repositories.aggregate_repo import AggregateRepository
from app.db.repositories.device_repo import DeviceRepository
from app.db.repositories.event_repo import EventRepository
from app.db.repositories.intent_repo import IntentRepository
from app.db.repositories.llm_usage_repo import LlmUsageRepository
from app.db.repositories.profile_repo import ProfileRepository
from app.db.repositories.proposal_repo import ProposalRepository
from app.db.repositories.task_repo import TaskRepository
from app.db.repositories.user_repo import UserRepository


class AsyncUnitOfWork:
    """Atomic Unit of Work coordinating all repositories over a single AsyncSession."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory
        self._session: AsyncSession | None = None

    async def __aenter__(self) -> AsyncUnitOfWork:
        self._session = self._session_factory()
        self.users = UserRepository(self._session)
        self.admin = AdminRepository(self._session)
        self.devices = DeviceRepository(self._session)
        self.profiles = ProfileRepository(self._session)
        self.tasks = TaskRepository(self._session)
        self.intents = IntentRepository(self._session)
        self.proposals = ProposalRepository(self._session)
        self.events = EventRepository(self._session)
        self.aggregates = AggregateRepository(self._session)
        self.llm_usage = LlmUsageRepository(self._session)
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        if self._session is None:
            return
        try:
            if exc_type is not None:
                await self._session.rollback()
        finally:
            await self._session.close()
            self._session = None

    @property
    def session(self) -> AsyncSession:
        if self._session is None:
            raise RuntimeError("UnitOfWork must be used within an 'async with' block")
        return self._session

    async def commit(self) -> None:
        await self.session.commit()

    async def rollback(self) -> None:
        await self.session.rollback()

    async def flush(self) -> None:
        await self.session.flush()

    async def ping(self) -> bool:
        result = await self.session.execute(text("SELECT 1"))
        return result.scalar_one() == 1
