"""The work table — §7.11.

Everything in this module exists to make one sentence true: *two overlapping
ticks must never double-process an item.* ADR-0002 consequence 1 says that is
guaranteed by `FOR UPDATE SKIP LOCKED` leasing and not by hoping the cron does
not overlap, because GitHub Actions gives no such assurance.

The four operations, and what each guarantees:

- `enqueue` is idempotent on `dedupe_key`. Re-running an ingest is a no-op.
- `claim` leases rows. A row leased by one tick is invisible to another.
- `complete` / `fail` end a lease. `fail` retries with exponential backoff up
  to `MAX_ATTEMPTS`, then stops — a row that retries forever is a queue that
  never drains.
- `recover_expired_leases` returns a crashed worker's rows to `ready`. This is
  the only reason a free Space being evicted mid-tick costs nothing.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Sequence
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.config import settings

#: §7.11 priority discipline. Live work always wins: a 2.3M-row MCA import
#: cannot delay a letter.
PRIORITY: Final[dict[str, int]] = {
    "send": 1,
    "gate": 2,
    "generate": 3,
    # M5. `score` shares priority 4 with `enrich`, and the column's CHECK is
    # 1–9 with every slot already named — so a kind added later either shares
    # one or forces a migration that renumbers the queue. Sharing is correct
    # here rather than merely convenient: both are per-candidate preparation
    # that must yield to a live draft and must outrank a corpus sweep, and
    # neither is waiting on the other. Within one priority the order is
    # `work_id`, which is arrival order.
    "score": 4,
    "enrich": 4,
    # M9. §7.1's DAG has neither, because §11.4 was written after it — the
    # same situation `score` was in. Both share priority 2 with `gate`, and
    # the sharing is argued rather than convenient:
    #
    # `poll` and `reply` are **live work about a real person who has already
    # written back**, which puts them above everything in the 3–9 band by
    # §7.11's own rule ("a 2.3M-row MCA import cannot delay a letter"), and
    # below `send` at 1 because a letter already approved and rendered is the
    # one thing in this queue that a person is waiting on.
    #
    # Sharing with `gate` rather than taking a number of their own is the
    # choice §7.11's 1–9 CHECK forces, and the right one here: a reply to
    # classify and a draft to re-gate are both cheap, both bounded, and
    # neither is waiting on the other. Within one priority the order is
    # `work_id`, which is arrival order — so a reply that arrived before a
    # regeneration was asked for is handled first.
    #
    # **`reply`'s position is not a safety mechanism**, and `handlers.replies`
    # says so at length: an unsubscribe is honoured by the guard inside the
    # send's transaction, not by being classified sooner.
    "poll": 2,
    "reply": 2,
    # `resurface` is a sweep, and it belongs with the other sweeps. It shares
    # 4 with `score` and `enrich` for want of a free slot; unlike them it is
    # one indexed UPDATE, so its position costs nothing either way.
    "resurface": 4,
    # M10. §9.4's four conditions, and the position is the whole of what
    # priority 2 buys here: **an alert's only value is latency.** A reputation
    # block read twenty minutes late has cost twenty minutes of sending from a
    # blocked identity, and an `uncertain` row nobody can see is §7.10's one
    # state that nothing clears on its own. Four indexed aggregate queries
    # cannot delay anything meaningfully, so the cost of putting it this high
    # is close to zero and the cost of putting it with the sweeps is a
    # 2.3M-row import standing between an operator and the knowledge that the
    # product has stopped.
    #
    # It sits below `send` at 1 for the reason §7.11 gives about live work: a
    # letter a person already approved is the one thing somebody is waiting
    # on, and the alert about it will still be true one item later.
    "alert": 2,
    "extract": 5,
    "resolve": 6,
    "embed": 7,
    "ingest": 8,
    "backfill": 9,
}

#: Kinds whose work is per-user and must carry `user_id` (§10.1 principle 5).
#:
#: **`enrich` was here and is not any more (M2).** §7.11's `kind` enum lists it
#: beside `generate`, `gate` and `send`, which is why it was grouped with
#: them; Appendix B settles it the other way. `email_candidate`,
#: `email_pattern` and `person` are all in the **shared corpus** half — "one
#: copy, read by every user" (§11.1) — so the work that fills them is corpus
#: work and carries no `user_id`.
#:
#: The cost of the old grouping was not cosmetic. A per-user `enrich` probes
#: the same founder's mailbox once per user, so N users means N `RCPT`
#: conversations against one mail server for one address — multiplying the
#: single cost `docs/04` says nobody prices, the probing IP's reputation, by
#: the size of the user base. The per-user half of M2 is which founders a
#: given user is shown (`candidate_score`, M3), not whether a mailbox exists.
#: **`score` was added by M5 and belongs here**, which is the opposite of
#: what happened to `enrich`. The test is the one §11.1 states: which half of
#: Appendix B does the work write to? `enrich` fills `email_candidate` and
#: `email_pattern`, which are shared corpus — one copy, read by every user.
#: `score` fills `candidate_score`, whose primary key *begins* with `user_id`,
#: and the same company scored for two users is two rows by design. A
#: corpus-scoped `score` would have to pick one user's profile to rank the
#: world against.
#: **M9 adds `poll` and `reply` and deliberately not `resurface`.** The test
#: §11.1 states, applied for the third time: which half of Appendix B does the
#: work write to? `poll` reads one user's `mailbox` and writes `message` rows
#: under their `thread`; `reply` writes `thread`, `outreach_event` and
#: `audit_log`, all of them per-user. `resurface` is a single indexed `UPDATE`
#: over every due snooze in the table — it writes per-user rows, but it is not
#: *about* a user, and giving it a `user_id` would turn one query into one
#: query per account to answer a question the index already answers in one
#: pass. The same shape as `embed`, and for the same reason.
#: **M10 adds `alert` and deliberately not here.** Same test, fourth time:
#: `alert_event` is in Appendix B's platform-owned group. Every one of §9.4's
#: four conditions is a property of the deployment rather than of an account —
#: the control plane is down, a source is failing, an ambiguous send needs a
#: person — and the only one that *touches* per-user rows (`uncertain` outbox
#: rows) is still answered by one count over the table. A per-user alert
#: evaluator would page once per account for one dead Space.
USER_SCOPED: Final[frozenset[str]] = frozenset(
    {"score", "generate", "gate", "send", "poll", "reply"}
)

#: Retry backoff, in seconds, indexed by attempt. Short enough that a transient
#: failure clears within one tick; long enough that a broken source is not
#: hammered. Capped, because an unbounded backoff is indistinguishable from a
#: dropped item.
BACKOFF_SECONDS: Final[tuple[int, ...]] = (0, 30, 120, 600, 1_800)


@dataclasses.dataclass(frozen=True, slots=True)
class Lease:
    """One claimed row. Frozen: a handler must not mutate the queue by hand."""

    work_id: int
    kind: str
    subject_id: str | None
    user_id: str | None
    priority: int
    payload: dict[str, Any]
    attempts: int


_CLAIM = text(
    """
    UPDATE work_item SET state = 'leased',
                         lease_until = now() + make_interval(secs => :lease_s),
                         attempts = attempts + 1
    WHERE work_id IN (
      SELECT work_id FROM work_item
      WHERE state = 'ready' AND not_before <= now() AND kind = ANY(:kinds)
      ORDER BY priority, work_id
      FOR UPDATE SKIP LOCKED
      LIMIT :lim
    )
    RETURNING work_id, kind, subject_id, user_id, priority, payload, attempts
    """
)

_RECOVER = text(
    """
    UPDATE work_item SET state = 'ready', lease_until = NULL
    WHERE state = 'leased' AND lease_until < now()
    RETURNING work_id
    """
)

_ENQUEUE = text(
    """
    INSERT INTO work_item (kind, subject_id, user_id, priority, payload,
                           dedupe_key, not_before)
    VALUES (:kind, :subject_id, :user_id, :priority, CAST(:payload AS jsonb),
            :dedupe_key, coalesce(:not_before, now()))
    ON CONFLICT (dedupe_key) DO NOTHING
    RETURNING work_id
    """
)


def enqueue(
    session: Session,
    kind: str,
    *,
    subject_id: str | None = None,
    user_id: str | None = None,
    priority: int | None = None,
    payload: str = "{}",
    dedupe_key: str | None = None,
    not_before: str | None = None,
) -> int | None:
    """Add a unit of work. Returns `None` when `dedupe_key` already existed.

    `None` is a success, not a failure: idempotent enqueueing is the property
    that lets any stage be replayed (§7.12).
    """
    if kind in USER_SCOPED and user_id is None:
        raise ValueError(f"work kind {kind!r} is per-user and needs user_id")
    row = session.execute(
        _ENQUEUE,
        {
            "kind": kind,
            "subject_id": subject_id,
            "user_id": user_id,
            "priority": priority if priority is not None else PRIORITY.get(kind, 5),
            "payload": payload,
            "dedupe_key": dedupe_key,
            "not_before": not_before,
        },
    ).first()
    return None if row is None else int(row[0])


def claim(session: Session, kinds: Sequence[str], limit: int | None = None) -> list[Lease]:
    """Lease up to `limit` ready rows of the given kinds (§7.11, verbatim)."""
    if not kinds:
        return []
    rows = session.execute(
        _CLAIM,
        {
            "kinds": list(kinds),
            "lim": limit if limit is not None else settings().claim_batch,
            "lease_s": settings().lease_seconds,
        },
    ).all()
    return [
        Lease(
            work_id=r.work_id,
            kind=r.kind,
            subject_id=r.subject_id,
            user_id=r.user_id,
            priority=r.priority,
            payload=r.payload or {},
            attempts=r.attempts,
        )
        for r in rows
    ]


def complete(session: Session, work_id: int) -> None:
    session.execute(
        text(
            "UPDATE work_item SET state = 'done', lease_until = NULL, "
            "last_error = NULL, finished_at = now() "
            "WHERE work_id = :id AND state = 'leased'"
        ),
        {"id": work_id},
    )


def fail(session: Session, work_id: int, error: str, *, attempts: int) -> str:
    """End a lease in failure. Returns the state the row landed in.

    The error text is truncated: `last_error` is for a human reading the queue,
    and a 40 kB traceback in a 500 MB database (§9.2) is a storage decision
    nobody made on purpose.
    """
    give_up = attempts >= settings().max_attempts
    backoff = BACKOFF_SECONDS[min(attempts, len(BACKOFF_SECONDS) - 1)]
    session.execute(
        text(
            """
            UPDATE work_item
               SET state       = :state,
                   lease_until = NULL,
                   last_error  = :err,
                   not_before  = CASE WHEN :state = 'ready'
                                      THEN now() + make_interval(secs => :backoff)
                                      ELSE not_before END,
                   finished_at = CASE WHEN :state = 'failed' THEN now() ELSE NULL END
             WHERE work_id = :id AND state = 'leased'
            """
        ),
        {
            "id": work_id,
            "state": "failed" if give_up else "ready",
            "err": error[:2_000],
            "backoff": backoff,
        },
    )
    return "failed" if give_up else "ready"


def recover_expired_leases(session: Session) -> int:
    """Return rows whose lease ran out to `ready`. Run at the top of a tick."""
    return len(session.execute(_RECOVER).all())


def depth_by_stage(session: Session) -> dict[str, dict[str, int]]:
    """§9.3 dashboard number 1 — queue depth by stage."""
    rows = session.execute(
        text("SELECT kind, state, count(*) AS n FROM work_item GROUP BY kind, state")
    ).all()
    out: dict[str, dict[str, int]] = {}
    for r in rows:
        out.setdefault(r.kind, {})[r.state] = int(r.n)
    return out
