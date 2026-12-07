"""`POST /tick` — the control plane's whole body of work (§7.2).

> `POST /tick` is authenticated, idempotent, and bounded: it claims up to
> `budget_ms` of work from `work_item` and returns a summary.

Four properties, each of which something downstream depends on:

**Idempotent.** Two overlapping ticks never double-process an item. The lease
in §7.11 does this, not the cron's politeness. ADR-0002 consequence 1.

**Bounded.** The budget is checked before each claim round *and* the round size
is trimmed to what the remaining budget plausibly allows, so a tick overruns by
at most one item rather than by one batch. GitHub's job gives `curl` 240 s and
asks for 200 s of work; the 40 s difference is the Space's cold start.

**One item, one transaction.** A handler that fails rolls back its own work and
nothing else. A tick that processed nine items and failed on the tenth keeps the
nine — otherwise a single poison row would stall the queue forever.

**Honest when it cannot proceed.** A kind the quota ledger will not admit is
reported as deferred, not attempted. §9.8 calls "Groq exhausted mid-queue"
expected rather than an incident, and that is only true if the tick says so
instead of failing halfway through a batch.
"""

from __future__ import annotations

import dataclasses
import logging
import secrets
import time
from collections.abc import Sequence
from typing import Any

from margin import quota, schedule, work
from margin.config import settings
from margin.db import session as db_session
from margin.handlers import NoHandler, handler_for, implemented, load_extra

log = logging.getLogger("margin.tick")

#: Reserve at the end of the budget so the summary is still written and
#: returned rather than the request timing out mid-response.
RESERVE_MS = 1_500

#: Starting estimate of how long one item takes, in ms. Replaced by the
#: measured mean as soon as the tick has processed anything — G13 says every
#: timing number in the blueprint is a budget, so this one measures itself.
INITIAL_COST_MS = 250.0


@dataclasses.dataclass(slots=True)
class TickSummary:
    """What the tick returns, and what §9.3's dashboard reads."""

    trace_id: str
    duration_ms: int
    budget_ms: int
    recovered_leases: int = 0
    scheduled: dict[str, int] = dataclasses.field(default_factory=dict)
    claimed: int = 0
    done: int = 0
    failed: int = 0
    retried: int = 0
    deferred: list[str] = dataclasses.field(default_factory=list)
    budget_exhausted: bool = False
    queue_depth: dict[str, dict[str, int]] = dataclasses.field(default_factory=dict)
    quota_remaining: dict[str, int] = dataclasses.field(default_factory=dict)
    errors: list[dict[str, Any]] = dataclasses.field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


def _elapsed_ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def run_tick(
    *,
    budget_ms: int | None = None,
    kinds: Sequence[str] | None = None,
    trace_id: str | None = None,
) -> TickSummary:
    """Advance the pipeline for at most `budget_ms`, then report."""
    cfg = settings()
    budget = min(budget_ms or cfg.tick_default_budget_ms, cfg.tick_max_budget_ms)
    trace = trace_id or f"tr_{secrets.token_hex(8)}"
    started = time.monotonic()
    summary = TickSummary(trace_id=trace, duration_ms=0, budget_ms=budget)

    load_extra()
    all_kinds = list(kinds) if kinds else implemented()

    # 1 — expired leases first. A worker evicted mid-item (§9.8, "Space
    #     asleep") left rows `leased`; until they are released nobody can
    #     claim them, and the queue looks busy while nothing moves.
    with db_session() as s:
        summary.recovered_leases = work.recover_expired_leases(s)

    # 2 — cadences. The cron knows nothing about hourly or nightly work; this
    #     is where a twenty-minute tick turns into §9.11's nightly job.
    with db_session() as s:
        summary.scheduled = schedule.due(s)

    # 3 — drain, inside the budget.
    mean_cost_ms = INITIAL_COST_MS
    processed = 0

    while True:
        remaining_ms = budget - _elapsed_ms(started) - RESERVE_MS
        if remaining_ms <= 0:
            summary.budget_exhausted = True
            break

        with db_session() as s:
            admissible = quota.admissible_kinds(s, all_kinds)
        deferred = sorted(set(all_kinds) - set(admissible))
        if deferred:
            summary.deferred = deferred
        if not admissible:
            break

        # Trim the round to what the budget can plausibly finish, so an
        # overrun is at most one item rather than a whole batch.
        room = max(1, int(remaining_ms / max(mean_cost_ms, 1.0)))
        batch = min(cfg.claim_batch, room)

        with db_session() as s:
            leases = work.claim(s, admissible, limit=batch)
        if not leases:
            break
        summary.claimed += len(leases)

        for lease in leases:
            item_started = time.monotonic()
            try:
                handler = handler_for(lease.kind)
            except NoHandler as exc:
                # Not retryable: nothing will implement this kind between now
                # and the next tick, so burn the attempts and let it rest in
                # `failed` where the queue view shows it.
                with db_session() as s:
                    work.fail(s, lease.work_id, str(exc), attempts=cfg.max_attempts)
                summary.failed += 1
                summary.errors.append(
                    {"work_id": lease.work_id, "kind": lease.kind, "error": str(exc)}
                )
                log.warning("no handler", extra={"kind": lease.kind, "trace": trace})
                continue

            try:
                with db_session() as s:
                    result = handler(s, lease)
                    work.complete(s, lease.work_id)
                summary.done += 1
                log.info(
                    "item done",
                    extra={
                        "trace": trace,
                        "kind": lease.kind,
                        "work_id": lease.work_id,
                        "duration_ms": int((time.monotonic() - item_started) * 1000),
                        "result": result,
                    },
                )
            except Exception as exc:  # noqa: BLE001 - one poison row must not stop the tick
                detail = f"{type(exc).__name__}: {exc}"
                with db_session() as s:
                    landed = work.fail(s, lease.work_id, detail, attempts=lease.attempts)
                if landed == "failed":
                    summary.failed += 1
                else:
                    summary.retried += 1
                summary.errors.append(
                    {"work_id": lease.work_id, "kind": lease.kind, "error": detail[:300]}
                )
                log.exception("item failed", extra={"trace": trace, "kind": lease.kind})

            processed += 1
            observed = (time.monotonic() - item_started) * 1000
            # Exponential moving mean: one slow item should bias the next
            # round's size a little, not dominate it.
            mean_cost_ms = 0.7 * mean_cost_ms + 0.3 * max(observed, 1.0)

    # 4 — liveness and the dashboard numbers (§9.3).
    with db_session() as s:
        summary.queue_depth = work.depth_by_stage(s)
        summary.quota_remaining = quota.snapshot(s)
        # Recorded unconditionally: the tick ran to completion and said what
        # happened. A tick during which every item failed is still a live
        # control plane, and §9.4 alerts on failed *items*, not on this row.
        schedule.record_tick(s, cursor=trace)

    summary.duration_ms = _elapsed_ms(started)
    log.info("tick", extra={"trace": trace, **summary.as_dict()})
    return summary
