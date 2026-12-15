"""The source registry — doc 04's "a new source is a file, not a refactor".

> Each ingest module implements one protocol — `discover() -> fetch() ->
> parse() -> emit()` — so a new source is a file, not a refactor.

The protocol is a `SourceSpec` and a `run(ctx)` function. `run` does the four
steps because for a paged API they interleave — you discover resource ids,
fetch a page, parse it, emit it, and then fetch the next page from a cursor the
emit step advanced — and a four-method interface that has to be driven in a
loop by its caller is a loop with its state spread across two files.

What the registry carries beyond the function is doc 04's source table, as
data: the licence, the cadence, the trust rank and the freshness SLA. Each has
a reader:

- `kind` maps to a survivorship **tier** (`margin.facts.SOURCE_TIER`), so a
  registry beats an aggregator on an incorporation date without anybody
  writing that rule twice.
- `cadence` becomes a `margin.schedule.Cadence`, so §7.4's "weekly / daily /
  hourly" is one list rather than a comment.
- `freshness_sla` is what `GET /ingest/status` compares against, and doc 04's
  breach behaviour is **abstention, not penalty**: a stale source stops
  contributing.
- `licence` is in the table because §0.4's constraint is "no scraping against
  terms of service", and a source whose licence nobody wrote down is a source
  nobody checked.

**`budget_ms` is respected inside a source, not around it.** A tick that calls
an ingest handler with 200 s left cannot interrupt it, so each source takes a
deadline and returns at it, leaving its cursor where it got to. That is why
every adapter's loop tests the clock, and why a half-finished import is a
correct outcome rather than a failure.
"""

from __future__ import annotations

import dataclasses
import logging
import time
from collections.abc import Callable
from datetime import timedelta
from typing import Any, Final

from sqlalchemy.orm import Session

from margin.ingest.contract import Contract

log = logging.getLogger("margin.ingest")


@dataclasses.dataclass(slots=True)
class RunContext:
    """What a source gets, and the clock it has to respect."""

    session: Session
    source_key: str
    #: Monotonic deadline. A source returns before this, with its cursor saved.
    deadline: float
    #: Free-form, from `work_item.payload` — `{"full_refresh": true}`, a page
    #: cap for a smoke run, a single resource id to re-read.
    payload: dict[str, Any] = dataclasses.field(default_factory=dict)

    @property
    def remaining_seconds(self) -> float:
        return max(0.0, self.deadline - time.monotonic())

    @property
    def expired(self) -> bool:
        return self.remaining_seconds <= 0.0

    def flag(self, name: str, default: Any = None) -> Any:
        return self.payload.get(name, default)


Runner = Callable[[RunContext], dict[str, Any]]


@dataclasses.dataclass(frozen=True, slots=True)
class SourceSpec:
    """doc 04's source-registry row, as code."""

    key: str
    kind: str
    licence: str
    cadence: timedelta
    trust_rank: int
    freshness_sla: timedelta
    extractor: str
    run: Runner
    contract: Contract | None = None
    #: `False` for a source that cannot run without an operator action — a key
    #: in the environment, or a file dropped in a directory. A disabled source
    #: is reported as disabled by `GET /ingest/status` rather than failing
    #: every twenty minutes, which is the difference between a known gap and a
    #: red queue.
    requires: str = ""
    note: str = ""

    @property
    def tier(self) -> str:
        from margin.facts import SOURCE_TIER, UNKNOWN_TIER

        return SOURCE_TIER.get(self.kind, UNKNOWN_TIER)

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "kind": self.kind,
            "tier": self.tier,
            "licence": self.licence,
            "cadence_seconds": int(self.cadence.total_seconds()),
            "trust_rank": self.trust_rank,
            "freshness_sla_seconds": int(self.freshness_sla.total_seconds()),
            "extractor": self.extractor,
            "requires": self.requires,
            "note": self.note,
        }


REGISTRY: Final[dict[str, SourceSpec]] = {}


def register(spec: SourceSpec) -> SourceSpec:
    if spec.key in REGISTRY:
        raise RuntimeError(f"two sources registered as {spec.key!r}")
    REGISTRY[spec.key] = spec
    return spec


def spec_for(source_key: str) -> SourceSpec:
    try:
        return REGISTRY[source_key]
    except KeyError:
        raise KeyError(
            f"no source registered as {source_key!r}; known: {sorted(REGISTRY)}"
        ) from None


def load_sources() -> list[str]:
    """Import every adapter, registering it. Idempotent."""
    from margin.ingest.sources import dpiit, mca, openings, rss, yc  # noqa: F401

    return sorted(REGISTRY)
