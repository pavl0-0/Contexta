from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession


class BaseRepository:
    """Base class for all typed asynchronous SQLAlchemy repositories."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
