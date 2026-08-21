"""Engine and session plumbing.

Synchronous SQLAlchemy behind synchronous route handlers, which FastAPI runs in a threadpool. The
work per request is one short transaction; an async driver would add a concurrency model to reason
about without removing the thing that actually bounds throughput here, which is the database.
"""

from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from .config import Settings, get_settings

_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None


def build_engine(settings: Settings) -> Engine:
    kwargs: dict = {"echo": settings.sql_echo, "future": True, "pool_pre_ping": True}
    if settings.database_url.startswith("sqlite"):
        # The test suite runs against a single in-memory database shared across connections; a
        # StaticPool keeps that one connection alive instead of discarding the schema with it.
        from sqlalchemy.pool import StaticPool

        kwargs.update(
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
            pool_pre_ping=False,
        )
    else:
        kwargs.update(pool_size=10, max_overflow=20, pool_recycle=1800)
    engine = create_engine(settings.database_url, **kwargs)

    if engine.dialect.name == "sqlite":

        @event.listens_for(engine, "connect")
        def _enforce_foreign_keys(dbapi_connection, _record):  # pragma: no cover - trivial
            # SQLite ignores ON DELETE CASCADE unless asked. Without this the cascading-erasure
            # test would pass on Postgres and quietly do nothing here.
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


def init_engine(settings: Settings | None = None) -> Engine:
    global _engine, _SessionLocal
    settings = settings or get_settings()
    _engine = build_engine(settings)
    _SessionLocal = sessionmaker(bind=_engine, autoflush=False, expire_on_commit=False)
    return _engine


def get_engine() -> Engine:
    return _engine if _engine is not None else init_engine()


def get_sessionmaker() -> sessionmaker[Session]:
    if _SessionLocal is None:
        init_engine()
    assert _SessionLocal is not None
    return _SessionLocal


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one transaction per request, rolled back on any escaping exception."""
    session = get_sessionmaker()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
