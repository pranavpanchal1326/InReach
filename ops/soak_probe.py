"""The soak harness's workload handler. **Not production code.**

Loaded into the worker through `MARGIN_EXTRA_HANDLERS=soak_probe`, the same
door M1's stages will use, so the 72-hour soak exercises the real tick, the
real leasing and the real HTTP surface without a test hook inside `margin`.

Its one interesting property is that **double-processing is impossible to miss**.
`soak.processed.work_id` is a primary key, so if two overlapping ticks ever
hand the same row to a handler, the second insert raises a unique violation and
the soak reports a failed item. The assertion is in the database, not in a
comparison somebody has to remember to write.

It does a little real work — a write, a read and a `pg_sleep` — so that tick
durations and connection behaviour over 72 hours mean something. A handler that
returned instantly would prove only that the loop iterates.
"""

from __future__ import annotations

import os

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.handlers import register
from margin.work import Lease

#: Seconds of simulated work per item. Small by default: the soak's subject is
#: the control plane, and §9.2 gives the whole tick 20 s.
WORK_SECONDS = float(os.environ.get("SOAK_WORK_SECONDS", "0.02"))

DDL = (
    "CREATE SCHEMA IF NOT EXISTS soak",
    """
    CREATE TABLE IF NOT EXISTS soak.processed (
      work_id      bigint PRIMARY KEY,
      trace_id     text,
      processed_at timestamptz NOT NULL DEFAULT now()
    )
    """,
)


def ensure_schema(session: Session) -> None:
    for statement in DDL:
        session.execute(text(statement))


@register("soak_probe")
def handle(session: Session, lease: Lease) -> dict[str, object]:
    ensure_schema(session)
    session.execute(text("SELECT pg_sleep(:s)"), {"s": WORK_SECONDS})
    # The primary key is the whole assertion.
    session.execute(
        text("INSERT INTO soak.processed (work_id, trace_id) VALUES (:w, :t)"),
        {"w": lease.work_id, "t": str(lease.payload.get("trace") or "")},
    )
    return {"work_id": lease.work_id}
