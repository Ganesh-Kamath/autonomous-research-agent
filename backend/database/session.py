"""Async SQLAlchemy 2.x engine and session management with Neon & SQLite support."""

import logging
from collections.abc import AsyncGenerator
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from backend.config import get_settings
from backend.models.base import Base

logger = logging.getLogger(__name__)

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    """Return or lazily create the async SQLAlchemy engine."""
    global _engine
    if _engine is None:
        settings = get_settings()
        db_url = settings.effective_database_url
        connect_args: dict[str, Any] = {}
        engine_kwargs: dict[str, Any] = {
            "echo": settings.db_echo,
            "pool_pre_ping": True,
        }
        if db_url.startswith("sqlite"):
            connect_args["check_same_thread"] = False
            engine_kwargs["connect_args"] = connect_args
        else:
            # Conservative pool sizing for Neon serverless & low-RAM dev machine
            engine_kwargs["pool_size"] = 5
            engine_kwargs["max_overflow"] = 5
            engine_kwargs["pool_recycle"] = 300

        logger.info("Initializing database engine in mode=%s", settings.db_mode)
        _engine = create_async_engine(db_url, **engine_kwargs)
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Return or lazily create the async session factory."""
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            bind=get_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )
    return _session_factory


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency yielding an async database session."""
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
        finally:
            await session.close()


async def init_db() -> None:
    """Ensure schema exists in SQLite dev mode; verify connection."""
    settings = get_settings()
    engine = get_engine()
    if settings.db_mode == "sqlite_dev":
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        logger.info("SQLite development database initialized at %s", settings.resolved_sqlite_path)
    else:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        logger.info("Connected to Neon PostgreSQL database.")


async def close_db() -> None:
    """Dispose the database engine and reset cached factories."""
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
        _engine = None
    _session_factory = None


async def check_db_health() -> dict[str, Any]:
    """Execute a lightweight connectivity check and report explicit DB mode."""
    settings = get_settings()
    try:
        engine = get_engine()
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return {
            "ok": True,
            "mode": settings.db_mode,
            "detail": (
                "Neon PostgreSQL connected"
                if settings.db_mode == "neon_postgres"
                else f"SQLite development fallback ({settings.sqlite_db_path})"
            ),
        }
    except Exception as exc:
        logger.exception("Database health check failed")
        return {
            "ok": False,
            "mode": settings.db_mode,
            "detail": f"Database connection error: {type(exc).__name__}",
        }
