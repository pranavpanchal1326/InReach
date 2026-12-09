"""Per-source cursors, failure counting and backoff — §7.4's `ingest_watermark`.

> Every source keeps its position, so a run resumes rather than restarts.

Four things live on a watermark row and each answers a different question:

| column | question |
|---|---|
| `cursor` | where did the last run get to, and what validators did it see? |
| `last_run_at` | when did we last try? |
| `last_success_at` | when did we last succeed? |
| `consecutive_failures` / `backoff_until` | should we try at all right now? |

The pair `last_run_at` / `last_success_at` is the reason revision 0002 added
the first one. With only `last_success_at`, a source that has been attempted
every hour for three days and succeeded once looks exactly like a source with a
three-day cadence. §9.4 pages on ">24 h of failure" and that alert cannot be
written without both columns.

**Backoff is exponential with a ceiling and is per source, not per host.**
doc 04's `min(2^n, 3600) × U(0,1)` is the shape; the jitter matters because
four sources that fail together at a shared outage would otherwise retry in
lockstep forever. The ceiling matters because an unbounded backoff is
indistinguishable from a disabled source, and §9.4 wants to page rather than
have the queue quietly go silent.

**A watermark is advanced only on success.** A run that fetched three pages and
died on the fourth leaves the cursor at page three, so the retry resumes there.
That is the whole point of the table and it is why `advance` is a separate call
from `begin`.
"""

from __future__ import annotations

import dataclasses
import json
import random
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

#: doc 04's `min(2^n, 3600)` seconds, with full jitter applied at read time.
BACKOFF_CEILING_SECONDS: Final = 3_600

#: §9.4: "no successful ingest in 24 h" is the alerting boundary.
STALE_AFTER = timedelta(hours=24)


@dataclasses.dataclass(frozen=True, slots=True)
class Watermark:
    source_key: str
    cursor: dict[str, Any]
    last_run_at: datetime | None
    last_success_at: datetime | None
    consecutive_failures: int
    backoff_until: datetime | None

    @property
    def in_backoff(self) -> bool:
        return self.backoff_until is not None and self.backoff_until > datetime.now(UTC)

    @property
    def backoff_seconds_remaining(self) -> int:
        """How much longer this source has asked to be left alone.

        Reported rather than merely obeyed: a scheduled run that skips a source
        in backoff has to say how long the wait is, or an operator watching
        `/ingest/status` cannot tell a source that is resting from one that is
        broken.
        """
        if not self.in_backoff or self.backoff_until is None:
            return 0
        return max(0, int((self.backoff_until - datetime.now(UTC)).total_seconds()))

    @property
    def stale(self) -> bool:
        """`True` when nothing has succeeded inside §9.4's window.

        A source that has *never* succeeded is stale. That is deliberate and it
        is the same choice `/health` makes about a control plane that has never
        ticked: `None` is not "fresh".
        """
        if self.last_success_at is None:
            return True
        return datetime.now(UTC) - self.last_success_at > STALE_AFTER

    @property
    def validators(self) -> dict[str, str]:
        """The conditional-GET headers the last successful fetch earned."""
        return {
            k: str(v)
            for k, v in self.cursor.items()
            if k in ("etag", "last_modified") and v
        }

    def position(self, key: str, default: Any = None) -> Any:
        return self.cursor.get(key, default)


_READ = text(
    """
    SELECT source_key, cursor, last_run_at, last_success_at,
           consecutive_failures, backoff_until
      FROM ingest_watermark WHERE source_key = :k
    """
)

_ENSURE = text(
    """
    INSERT INTO ingest_watermark (source_key, cursor) VALUES (:k, '{}'::jsonb)
    ON CONFLICT (source_key) DO NOTHING
    """
)


def _row_to_watermark(row: Any) -> Watermark:
    return Watermark(
        source_key=row.source_key,
        cursor=dict(row.cursor or {}),
        last_run_at=row.last_run_at,
        last_success_at=row.last_success_at,
        consecutive_failures=int(row.consecutive_failures or 0),
        backoff_until=row.backoff_until,
    )


def read(session: Session, source_key: str) -> Watermark:
    """The watermark, creating an empty one if the source has never run."""
    row = session.execute(_READ, {"k": source_key}).first()
    if row is None:
        session.execute(_ENSURE, {"k": source_key})
        row = session.execute(_READ, {"k": source_key}).one()
    return _row_to_watermark(row)


def begin(session: Session, source_key: str) -> Watermark:
    """Mark an attempt and return the watermark it starts from.

    Raises nothing when the source is in backoff — the caller decides, because
    a manual run should be able to override a backoff and a scheduled one
    should not.
    """
    wm = read(session, source_key)
    session.execute(
        text("UPDATE ingest_watermark SET last_run_at = now() WHERE source_key = :k"),
        {"k": source_key},
    )
    return wm


def advance(session: Session, source_key: str, cursor: dict[str, Any]) -> None:
    """Record success and move the cursor. Clears backoff and the failure count.

    The cursor is **merged**, not replaced: a run that advanced a page number
    but got a `304` with no new `ETag` must not erase the validator it already
    had, and a run that refreshed validators must not reset the page.
    """
    session.execute(
        text(
            """
            INSERT INTO ingest_watermark (source_key, cursor, last_run_at,
                                          last_success_at, consecutive_failures,
                                          backoff_until)
            VALUES (:k, CAST(:cur AS jsonb), now(), now(), 0, NULL)
            ON CONFLICT (source_key) DO UPDATE
               SET cursor = ingest_watermark.cursor || CAST(:cur AS jsonb),
                   last_run_at = now(),
                   last_success_at = now(),
                   consecutive_failures = 0,
                   backoff_until = NULL
            """
        ),
        {"k": source_key, "cur": json.dumps(cursor)},
    )


def reset_cursor(session: Session, source_key: str, cursor: dict[str, Any]) -> None:
    """Replace the cursor outright. For a full re-import, and nothing else.

    Separate from `advance` because "start again from the top" and "I made
    progress" must not be the same call: one of them loses a resume point and
    the other is how a resumable pipeline works.
    """
    session.execute(
        text(
            """
            INSERT INTO ingest_watermark (source_key, cursor) VALUES (:k, CAST(:cur AS jsonb))
            ON CONFLICT (source_key) DO UPDATE SET cursor = CAST(:cur AS jsonb)
            """
        ),
        {"k": source_key, "cur": json.dumps(cursor)},
    )


def fail(
    session: Session, source_key: str, *, retry_after_seconds: float | None = None
) -> datetime:
    """Record a failure and set `backoff_until`. Returns when to retry.

    `retry_after_seconds` is the host's own answer (doc 04: honour `Retry-After`
    exactly) and overrides the computed backoff in both directions — a host
    asking for an hour gets an hour even on the first failure, and a host
    asking for ten seconds gets ten even on the fifth.
    """
    wm = read(session, source_key)
    failures = wm.consecutive_failures + 1
    if retry_after_seconds is not None:
        delay = max(0.0, float(retry_after_seconds))
    else:
        ceiling = min(2.0**failures, BACKOFF_CEILING_SECONDS)
        # Full jitter, as doc 04 specifies. A floor of one second keeps a first
        # failure from retrying inside the same tick.
        delay = max(1.0, ceiling * random.random())  # noqa: S311 - jitter, not a secret
    until = datetime.now(UTC) + timedelta(seconds=delay)
    session.execute(
        text(
            """
            INSERT INTO ingest_watermark (source_key, cursor, last_run_at,
                                          consecutive_failures, backoff_until)
            VALUES (:k, '{}'::jsonb, now(), 1, :until)
            ON CONFLICT (source_key) DO UPDATE
               SET last_run_at = now(),
                   consecutive_failures = ingest_watermark.consecutive_failures + 1,
                   backoff_until = :until
            """
        ),
        {"k": source_key, "until": until},
    )
    return until


def status(session: Session, *, include_robots: bool = False) -> list[dict[str, Any]]:
    """Every source's freshness, for `GET /ingest/status` and §9.3's number 2.

    The robots cache shares this table (`robots:<host>` keys) and is excluded by
    default: it is a cache, not a source, and listing 150,000 host entries
    beside eight sources would make the useful part unreadable.
    """
    rows = session.execute(
        text(
            """
            SELECT source_key, cursor, last_run_at, last_success_at,
                   consecutive_failures, backoff_until,
                   extract(epoch FROM now() - last_success_at) AS age_seconds
              FROM ingest_watermark
             WHERE (:include_robots OR source_key NOT LIKE 'robots:%')
             ORDER BY source_key
            """
        ),
        {"include_robots": include_robots},
    ).all()
    out = []
    for row in rows:
        wm = _row_to_watermark(row)
        out.append(
            {
                "source_key": wm.source_key,
                "cursor": wm.cursor,
                "last_run_at": wm.last_run_at.isoformat() if wm.last_run_at else None,
                "last_success_at": (
                    wm.last_success_at.isoformat() if wm.last_success_at else None
                ),
                "age_seconds": None if row.age_seconds is None else round(float(row.age_seconds)),
                "consecutive_failures": wm.consecutive_failures,
                "backoff_until": wm.backoff_until.isoformat() if wm.backoff_until else None,
                "stale": wm.stale,
            }
        )
    return out
