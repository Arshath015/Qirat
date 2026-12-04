"""SQLAlchemy engine/session. SQLite in dev; any SQLAlchemy URL (Postgres) in prod."""
from __future__ import annotations

from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    pass


def make_engine(url: str | None = None):
    url = url or get_settings().database_url
    if url.startswith("sqlite:///") and ":memory:" not in url:
        Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    # a pooled Postgres (PgBouncer) cannot keep prepared statements
    extra = {"connect_args": {"prepare_threshold": None}} if url.startswith("postgresql+psycopg") else {}
    return create_engine(url, future=True, pool_pre_ping=True, **extra)


def make_session_factory(engine):
    return sessionmaker(engine, expire_on_commit=False)
