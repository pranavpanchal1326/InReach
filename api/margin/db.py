"""Engine and session. One database (§7.13)."""

from __future__ import annotations

import functools
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, cast

from sqlalchemy import CursorResult, Engine, create_engine
from sqlalchemy.engine import Result
from sqlalchemy.orm import Session, sessionmaker

from margin.config import settings


def affected(result: Result[Any]) -> int:
    """How many rows a DML statement touched.

    `Session.execute` is declared to return `Result`, and `rowcount` lives on
    `CursorResult` — the subclass it actually returns for an INSERT, UPDATE or
    DELETE. Reading `.rowcount` off the declared type is correct at runtime
    and a type error on paper, which is why it appeared eleven times in this
    package and `mypy` flagged all eleven.

    One cast here, named once, rather than eleven `# type: ignore` comments
    that would each have to be re-justified. `-1` is possible in principle (a
    driver that does not report), so callers that treat the count as a
    decision should say what they do with it; every current caller is
    reporting a number or asserting a row was found.
    """
    return cast("CursorResult[Any]", result).rowcount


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
