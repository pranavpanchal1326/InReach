"""Engine and session. One database (§7.13)."""

from __future__ import annotations

import functools
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from margin.config import settings


@functools.lru_cache(maxsize=1)
def engine() -> Engine:
    return create_engine(
        settings().database_url,
        # Supabase's free tier has a low connection ceiling and the control
        # plane shares it with the API. Small pool, pre-ping, and recycle well
        # inside the pooler's idle timeout.
        pool_size=4,
        max_overflow=4,
        pool_pre_ping=True,
        pool_recycle=240,
        future=True,
    )


@functools.lru_cache(maxsize=1)
def session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=engine(), expire_on_commit=False, future=True)


@contextmanager
def session() -> Iterator[Session]:
    s = session_factory()()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
