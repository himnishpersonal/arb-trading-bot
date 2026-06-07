"""Async SQLAlchemy engine and session helpers."""

from __future__ import annotations

from collections.abc import AsyncIterator
import logging
from pathlib import Path
from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from arb_bot.config import get_settings
from arb_bot.db.base import Base


LOGGER = logging.getLogger(__name__)


def _build_database_url(db_path: str) -> str:
    """Build an async SQLite database URL from a filesystem path."""
    return f"sqlite+aiosqlite:///{Path(db_path)}"


SETTINGS = get_settings()
DATABASE_URL = _build_database_url(SETTINGS.DB_PATH)

engine: AsyncEngine = create_async_engine(
    DATABASE_URL,
    future=True,
)


@event.listens_for(engine.sync_engine, "connect")
def _enable_sqlite_foreign_keys(dbapi_connection: Any, _: Any) -> None:
    """Enable SQLite foreign key enforcement for every new connection."""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys = ON")
    finally:
        cursor.close()


AsyncSessionLocal: async_sessionmaker[AsyncSession] = async_sessionmaker(
    bind=engine,
    expire_on_commit=False,
)


async def get_session() -> AsyncIterator[AsyncSession]:
    """Yield an async SQLAlchemy session."""
    async with AsyncSessionLocal() as session:
        yield session


async def init_db() -> None:
    """Create all known tables and log the resulting table count."""
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    LOGGER.info("initialized database schema", extra={"table_count": len(Base.metadata.tables)})
