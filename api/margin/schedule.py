"""Cadences — what the tick enqueues without being asked.

ADR-0002 moved the *schedule* outside the compute. This module is the other
half of that: the **cadences** stay inside, as data, so that a twenty-minute
cron that knows nothing about the pipeline still produces hourly, daily and
weekly work.

The whole mechanism is one line of arithmetic. Each cadence's `dedupe_key`
carries the period bucket it belongs to, so enqueueing it is idempotent on
`work_item.dedupe_key` (§7.11) and the cron may fire twice, late, or not at all:

- fires twice in a bucket → the second insert is a no-op
- fires late → the bucket is still due, so the work happens, just later
- is dropped → the next tick picks the bucket up

That is what makes the system *late, never wrong* (ADR-0002 consequence 3),
and it is why nothing here needs a lock or a leader.

M3 adds a second control-plane cadence — the embed sweep — for the same
reason the retention job is one: it is work nobody asks for by name, it must
happen whether or not anything was ingested (a company's text can change
through entity resolution, not only through ingest), and a stage that only runs
when something remembers to enqueue it is a stage that silently stops.

M0 declared one cadence, because M0 built the control plane and not the stages
(§10.1 principle 2): declaring §7.4's source cadences before their handlers
existed would only have manufactured `failed` rows. M1 brings the handlers, so
the source cadences arrive with them — read off the source registry by
`source_cadences()` rather than written out a second time here, because a
cadence stated twice is a cadence that will eventually disagree with itself.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import work

#: The watermark row under which the control plane records its own liveness.
#: §9.4 pages on "no successful tick in 2 h"; that alert needs somewhere to
#: read the last success from, and a watermark is exactly what this is.
TICK_WATERMARK: Final = "control_plane.tick"


@dataclasses.dataclass(frozen=True, slots=True)
class Cadence:
    """A periodic unit of work."""

    source_key: str
    kind: str
    every: timedelta
    #: Offset into the period, so a nightly job can be nightly at a time.
    offset: timedelta = timedelta()
    priority: int | None = None
    #: JSON, as `work_item.payload` stores it. An `ingest` needs to be told
    #: which source it is for, and a cadence is the only thing that knows.
    payload: str = "{}"

    def bucket(self, now: datetime) -> datetime:
        """The start of the period `now` falls in, after the offset."""
        epoch = datetime(1970, 1, 1, tzinfo=UTC) + self.offset
        periods = (now - epoch) // self.every
        return epoch + periods * self.every

    def dedupe_key(self, now: datetime) -> str:
        return f"cadence:{self.source_key}@{self.bucket(now).isoformat()}"


CADENCES: Final[tuple[Cadence, ...]] = (
    # §9.11 — retention runs nightly, in the same tick loop as everything else.
    # 19:30 UTC puts it half an hour after §9.9's backup, so a night's deletions
    # are always in the following morning's dump rather than straddling it.
    Cadence("retain.nightly", "retain", timedelta(days=1), offset=timedelta(hours=19, minutes=30)),
    # M3 — the embed sweep (§7.6 stage 1b). Hourly rather than nightly, and
    # that is a decision about *freshness of retrieval* rather than about load:
    # a company that arrived from an RSS feed this morning is exactly the kind
    # of company `receptivity` is about, and one that cannot be retrieved until
    # tomorrow has been ingested and not indexed. The sweep is bounded by its
    # own partial index, so an hour in which nothing changed costs one index
    # scan that returns nothing.
    Cadence("embed.hourly", "embed", timedelta(hours=1), offset=timedelta(minutes=35)),
    # M9 — §11.4's "and resurface". Nightly at 20:10 UTC, which is forty
    # minutes after the retention job: a thread whose snooze came due is
    # resurfaced into a corpus the night's deletions have already been applied
    # to, so a conversation never returns pointing at a row that has just gone.
    #
    # **Not per-user, and not folded into the poll.** A user whose mailbox
    # grant lapsed must still see a snoozed thread come back — the snooze is a
    # decision they made about a conversation, and it has nothing to do with
    # whether a mailbox can be read. `handlers.replies.resurface` is the other
    # half of that argument.
    Cadence(
        "resurface.nightly",
        "resurface",
        timedelta(days=1),
        offset=timedelta(hours=20, minutes=10),
    ),
    # M10 — §9.4's four conditions, once per tick bucket. Twenty minutes is
    # §7.2's own cadence, so this is "every tick" expressed the way every
    # other cadence in this tuple is expressed, and it inherits the three
    # properties ADR-0002 argues for unchanged: a tick that fires twice
    # enqueues one evaluation, a tick that fires late evaluates late, a tick
    # that is dropped is picked up by the next one.
    #
    # **Not nightly, and the reason is the asymmetry in §9.4's own table.**
    # Two of the four conditions are about something a person must do now —
    # stop sending, adjudicate a row — and a nightly evaluation would make the
    # alert's latency sixteen hours worse than the queue's. The two slower
    # conditions (a source failing for a day, a stale control plane) cost
    # nothing by being asked more often, because each is one indexed read.
    #
    # Offset zero, deliberately: every other cadence here is spread so that a
    # monthly import and an hourly feed do not land in one tick, and this is
    # the one unit of work that *should* run in the same tick as everything
    # else — it is the thing that reports on what the rest of them did.
    Cadence("alert.tick", "alert", timedelta(minutes=20)),
)

#: Each source's cadence spreads across the period rather than landing on the
#: hour with every other one, so a monthly registry import and an hourly feed
#: do not arrive in the same tick and compete for the same budget.
_SOURCE_OFFSETS: Final[dict[str, timedelta]] = {
    "rss_funding": timedelta(minutes=5),
    "yc": timedelta(hours=2, minutes=20),
    "mca": timedelta(hours=3, minutes=40),
    "dpiit": timedelta(hours=4, minutes=50),
    "openings": timedelta(minutes=50),
}


def source_cadences() -> tuple[Cadence, ...]:
    """§7.4's per-source cadences, read off the source registry.

    Built from `SourceSpec.cadence` rather than written out again here, because
    a cadence stated in two places is a cadence that will disagree with itself:
    §7.4's table says YC is daily and RSS hourly, the adapter says so in its
    spec, and this function is the one that turns that into queue rows. A new
    source gets a cadence by being registered, not by being remembered.

    A source whose `runnable()` is false still gets its cadence. That is
    deliberate — an operator-file source with no file produces one `ingest` a
    month that reports itself disabled, which is visible in `/ingest/status`,
    where a silently absent cadence would not be.

    Returns nothing when `INGEST_ENABLED` is false. That gate is a scheduling
    gate and not an ingest gate: a row already in the queue still runs, so an
    operator can enqueue one by hand with it off. See `config.ingest_enabled`
    for why the test suite turns it off.
    """
    from margin.config import settings
    from margin.ingest import REGISTRY, load_sources

    cfg = settings()
    # `INGEST_SOURCES` names sources that run even with ingest off — compose
    # sets `openings`, which reads boards of companies already held and opens
    # no newsroom. A key nobody registered is ignored rather than raised:
    # the registry's own list is what `/ingest/status` reports against.
    allowed = {k.strip() for k in cfg.ingest_sources.split(",") if k.strip()}
    if not cfg.ingest_enabled and not allowed:
        return ()
    load_sources()
    keys = sorted(REGISTRY) if cfg.ingest_enabled else sorted(allowed & set(REGISTRY))
    return tuple(
        Cadence(
            source_key=spec.key,
            kind="ingest",
            every=spec.cadence,
            offset=_SOURCE_OFFSETS.get(spec.key, timedelta()),
            payload=json.dumps({"source_key": spec.key}),
        )
        for spec in (REGISTRY[k] for k in keys)
    )


def all_cadences() -> tuple[Cadence, ...]:
    """The control plane's own, plus every registered source's."""
    return CADENCES + source_cadences()


def due(
    session: Session, *, now: datetime | None = None, cadences: Iterable[Cadence] | None = None
) -> dict[str, int]:
    """Enqueue every cadence whose current bucket has not been enqueued.

    Returns the work ids created, keyed by `source_key`; a cadence already
    present for this bucket is simply absent from the result.
    """
    now = (now or datetime.now(UTC)).astimezone(UTC)
    created: dict[str, int] = {}
    for cadence in cadences if cadences is not None else all_cadences():
        work_id = work.enqueue(
            session,
            cadence.kind,
            priority=cadence.priority,
            payload=cadence.payload,
            dedupe_key=cadence.dedupe_key(now),
            not_before=cadence.bucket(now).isoformat(),
        )
        if work_id is not None:
            created[cadence.source_key] = work_id
    if cadences is None:
        created.update(mailbox_polls(session, now=now))
    return created


#: §11.4: "Gmail `historyId` polling on the existing `/tick`, **every five
#: minutes**." Pub/Sub push is better and unnecessary — five-minute reply
#: latency is immaterial to this product, and polling costs nothing.
POLL_EVERY: Final = timedelta(minutes=5)


def mailbox_polls(session: Session, *, now: datetime | None = None) -> dict[str, int]:
    """One `poll` per connected mailbox, per five-minute bucket.

    **Why this is a function and not a `Cadence`.** Every row in `CADENCES` is
    one unit of work with one dedupe key; a poll is one unit of work *per
    mailbox*, and the set of mailboxes changes while the system runs. A
    `Cadence` that enqueued a single `poll` would have to iterate the mailboxes
    inside the handler, which puts an unbounded loop inside one lease — the
    thing §7.11's whole design is to avoid — and would make one user's expired
    OAuth grant a failed work item for everybody else's mail.

    Everything else about it *is* a cadence, including the arithmetic: the
    dedupe key carries the bucket, so §7.11 makes a double enqueue a no-op and
    ADR-0002's three properties hold unchanged — fires twice, a no-op; fires
    late, the bucket is still due; dropped, the next tick picks it up.

    Only `status = 'connected'` mailboxes are enqueued. A revoked one would
    produce one `poll` every five minutes that reports `status=revoked`, which
    is a queue row per mailbox per bucket for the life of the account — the
    handler says so for the case where a revoke lands *between* the enqueue and
    the claim, and this stops it being the steady state.
    """
    at = (now or datetime.now(UTC)).astimezone(UTC)
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    bucket = epoch + ((at - epoch) // POLL_EVERY) * POLL_EVERY
    rows = session.execute(
        text(
            "SELECT mailbox_id, user_id FROM mailbox "
            " WHERE status = 'connected' ORDER BY mailbox_id"
        )
    ).all()
    created: dict[str, int] = {}
    for mailbox_id, user_id in rows:
        work_id = work.enqueue(
            session,
            "poll",
            subject_id=str(mailbox_id),
            user_id=str(user_id),
            payload=json.dumps({"mailbox_id": str(mailbox_id)}),
            dedupe_key=f"cadence:poll:{mailbox_id}@{bucket.isoformat()}",
            not_before=bucket.isoformat(),
        )
        if work_id is not None:
            created[f"poll.{mailbox_id}"] = work_id
    return created


def record_tick(session: Session, *, cursor: str) -> None:
    """Mark a successful tick. §9.4's liveness alert reads this row.

    The trace id is wrapped in `{"trace": ...}` because §7.4 specifies
    `cursor jsonb NOT NULL` and migration 0002 made the column match the
    specification. The shape is the one that migration chose when it converted
    the rows already there, so a cursor written before 0002 and one written
    after read the same way — which matters, because §7.12's forensics read
    this column by hand.
    """
    session.execute(
        text(
            """
            INSERT INTO ingest_watermark (source_key, cursor, last_success_at,
                                          consecutive_failures)
            VALUES (:key, jsonb_build_object('trace', CAST(:cursor AS text)), now(), 0)
            ON CONFLICT (source_key) DO UPDATE
               SET cursor = excluded.cursor,
                   last_success_at = now(),
                   consecutive_failures = 0,
                   backoff_until = NULL
            """
        ),
        {"key": TICK_WATERMARK, "cursor": cursor},
    )


def seconds_since_last_tick(session: Session) -> float | None:
    """`None` when no tick has ever succeeded — which `/health` must not read
    as "fresh". §9.4 treats a stale control plane as high severity."""
    row = session.execute(
        text(
            "SELECT extract(epoch FROM now() - last_success_at) AS age "
            "FROM ingest_watermark WHERE source_key = :key"
        ),
        {"key": TICK_WATERMARK},
    ).first()
    if row is None or row.age is None:
        return None
    return float(row.age)
