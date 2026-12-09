"""M1's four stages — `ingest`, `extract`, `resolve`, `backfill`.

§7.1's one architectural rule, which this module exists to obey:

> nothing calls the next stage directly. A handler takes a `Lease` and a
> `Session` and returns a short summary; enqueueing the next stage is a row it
> writes, not a function it calls.

So `ingest` does not resolve, and `resolve` does not embed. Each one finishes
its own work and leaves a `work_item` behind for whatever comes next. The whole
point is that a crash is survivable at any boundary: the row that was being
worked on goes back to `ready` when its lease expires, and the stage after it
has not yet been told anything.

Four kinds, and why there are four:

- **`ingest`** — fetch and land one source. Bounded by the tick's budget and by
  its own watermark, so a source that cannot finish in one tick finishes over
  several and a source that is in backoff is skipped rather than hammered.
- **`extract`** — the per-document stage. It is registered and it is honest:
  with no document-level extractor designed yet (gap **G4**, careers pages), it
  completes with `extracted: 0` and says which gap is open. That is deliberately
  not the same thing as being unimplemented — the stage exists, it is wired, and
  it has nothing to do yet. An unimplemented kind must land in `failed`
  (§9.11's rule, and `handlers.UNIMPLEMENTED` is how it says so); a stage with
  an empty queue must not.
- **`resolve`** — one pass of §7.5's blocking, scoring and merging.
- **`backfill`** — a re-run of a source from the beginning, by clearing its
  watermark cursor before enqueueing an `ingest`. The only way to re-read a
  source whose cursor has moved past something it got wrong.

Every handler returns counts rather than a status word, because the tick's
summary is what `/tick` shows an operator and "ok" tells them nothing.
"""

from __future__ import annotations

import json
import time
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import er, facts, work
from margin.handlers import register
from margin.ingest import RunContext, load_sources, spec_for
from margin.ingest import watermark as wm
from margin.work import Lease

#: How much of a tick one ingest may take. The tick has its own budget (§7.2);
#: this is a second, inner bound so that one slow source cannot consume the
#: whole of it and starve the other three.
INGEST_SECONDS: Final = 50.0

#: One resolve pass's share of a tick, for the same reason.
RESOLVE_SECONDS: Final = 25.0


def _source_key(lease: Lease) -> str:
    key = lease.payload.get("source_key") or lease.payload.get("source")
    if not key:
        raise ValueError(
            "ingest work needs a source_key in its payload; "
            f"work_id={lease.work_id} payload={lease.payload!r}"
        )
    return str(key)


@register("ingest")
def ingest(session: Session, lease: Lease) -> dict[str, Any]:
    """Fetch and land one source.

    Backoff is checked here rather than inside the adapter because the decision
    is the queue's, not the source's: §7.4 gives a source an exponential
    backoff after a failure, and a scheduled run must respect it while an
    operator's manual run must be able to override it. The payload flag is how
    an operator says so.
    """
    load_sources()
    key = _source_key(lease)
    spec = spec_for(key)

    mark = wm.read(session, key)
    if mark.in_backoff and not lease.payload.get("force"):
        # Not a failure. The source asked for time and the queue is giving it;
        # saying so in the summary is the difference between a visible wait and
        # an invisible one.
        return {
            "source": key,
            "skipped": "in_backoff",
            "retry_after_seconds": mark.backoff_seconds_remaining,
            "consecutive_failures": mark.consecutive_failures,
        }

    ctx = RunContext(
        session=session,
        source_key=key,
        deadline=time.monotonic() + float(lease.payload.get("seconds") or INGEST_SECONDS),
        payload=dict(lease.payload),
    )
    out = dict(spec.run(ctx))
    out["source"] = key
    out["kind"] = spec.kind
    out["tier"] = spec.tier

    # §7.1: the next stage is a row, not a call. A source that landed anything
    # has given the resolver new names to consider, and the resolver is the only
    # stage that can act on that.
    if _landed_anything(out):
        work.enqueue(
            session,
            "resolve",
            payload=json.dumps({"after": key}),
            # One resolve per source per day at most: a pass is a sweep over
            # blocking keys, not a job about one row, so ten ingests in an hour
            # want one pass and not ten.
            dedupe_key=f"resolve:{key}:{_today(session)}",
        )
        out["enqueued"] = "resolve"
        # Landed text is stale text: `land_many` writes `description`,
        # `tech_csv` and `recent_text`, and migration 0006's generated
        # `embed_digest` has already moved out from under whatever vector the
        # company had. One sweep per source per day, deduped the same way as
        # the resolve pass — the hourly cadence would pick these up anyway, and
        # this is what makes a fresh company retrievable in the tick that
        # landed it rather than up to an hour later.
        work.enqueue(
            session,
            "embed",
            payload=json.dumps({"after": key}),
            dedupe_key=f"embed:{key}:{_today(session)}",
        )
        out["enqueued_embed"] = True
    return out


def _landed_anything(out: dict[str, Any]) -> bool:
    landed = out.get("landed")
    if isinstance(landed, dict) and any(int(v or 0) for v in landed.values()):
        return True
    return bool(out.get("funding_events") or out.get("news_items") or out.get("rows_landed"))


def _today(session: Session) -> str:
    return str(session.execute(text("SELECT current_date")).scalar_one())


@register("extract")
def extract(session: Session, lease: Lease) -> dict[str, Any]:
    """The per-document stage.

    It is wired and it does nothing yet, which is a different condition from
    being unimplemented and is reported as such. §7.4's medallion flow is
    raw → parsed → canonical, and for all four M1 sources the parse happens in
    the adapter: a CSV row, a JSON object and an RSS item are already structured,
    so there is no document-level extraction step between landing and facts.

    The source that *would* need one is a company's own careers page, and
    Appendix F records that as gap **G4** — "careers-page extraction undesigned,
    blocks M1". ADR-0004 argues it should be demand-driven rather than
    corpus-wide, which also means it belongs behind M2's ranking rather than
    here. Until then this handler has an empty queue, and an empty queue is
    `done` with a count of zero, not `failed`.
    """
    subject = lease.subject_id
    pending: int = session.execute(
        text(
            """
            SELECT count(*) FROM raw_document d
              JOIN source s ON s.source_id = d.source_id
             -- Cast on both branches; a bare `:subject IS NULL` leaves
             -- Postgres with no type to infer. Same trap as `facts.py`'s
             -- subject filter.
             WHERE (CAST(:subject AS uuid) IS NULL
                    OR d.source_id = CAST(:subject AS uuid))
               AND s.kind = 'crawl'
            """
        ),
        {"subject": subject},
    ).scalar_one()
    return {
        "extracted": 0,
        "documents_awaiting_an_extractor": int(pending),
        "open_gap": "G4 — careers-page extraction undesigned (see ADR-0004)",
        "note": (
            "All four M1 sources parse in their adapter; there is no "
            "document-level extraction step between landing and facts."
        ),
    }


@register("resolve")
def resolve(session: Session, lease: Lease) -> dict[str, Any]:
    """One pass of §7.5.

    The pass is resumable and budget-bounded, so this handler enqueues *itself*
    again when it ran out of time with blocks still to read. That is the one
    place a stage legitimately follows itself: the work is unfinished, not
    handed on, and the alternative is a sweep that only ever covers as many
    blocks as fit in one tick.
    """
    seconds = float(lease.payload.get("seconds") or RESOLVE_SECONDS)
    out = er.resolve(
        session,
        blocks=int(lease.payload.get("blocks") or er.BLOCKS_PER_PASS),
        deadline=time.monotonic() + seconds,
    )
    if out.get("expired"):
        work.enqueue(
            session,
            "resolve",
            payload=json.dumps({"continuing": out.get("cursor")}),
            dedupe_key=f"resolve:continue:{out.get('cursor')}",
        )
        out["enqueued"] = "resolve"
    # A merge changes which facts share a subject, so the survivorship view of
    # the world has changed and the conflicts have to be settled again.
    if out.get("auto_merged"):
        facts.resolve_conflicts(session)
    return out


@register("backfill")
def backfill(session: Session, lease: Lease) -> dict[str, Any]:
    """Re-read a source from the beginning.

    §7.4's watermarks make an ingest cheap by refusing to look at what it has
    already seen, which is exactly what you do not want after fixing an
    extractor bug: the rows it got wrong are behind the cursor. This clears the
    cursor and enqueues an ingest, which is the only supported way to make a
    source forget.

    It does not delete anything. A re-read lands the same claims again, and
    §7.3's content addressing means an unchanged claim is the same `fact_id` and
    therefore the same row — so a backfill is idempotent for free, and a changed
    claim arrives as a new assertion beside the old one rather than on top of
    it. That is the ledger working as designed, and it is why "re-read the
    source" is a safe operator action rather than a dangerous one.
    """
    load_sources()
    key = _source_key(lease)
    spec = spec_for(key)
    before = wm.read(session, key)
    wm.reset_cursor(session, key, {})
    work_id = work.enqueue(
        session,
        "ingest",
        payload=json.dumps({"source_key": key, "force": True}),
        dedupe_key=f"backfill:{key}:{_today(session)}",
        priority=work.PRIORITY.get("ingest"),
    )
    return {
        "source": key,
        "cursor_cleared": dict(before.cursor or {}),
        "freshness_sla_hours": round(spec.freshness_sla.total_seconds() / 3600, 1),
        "enqueued_ingest": work_id,
        "facts_deleted": 0,
        "note": (
            "Nothing was deleted. A re-read lands the same `fact_id` for an "
            "unchanged claim (§7.3), so the backfill is idempotent, and a "
            "changed claim arrives beside the old one rather than over it."
        ),
    }
