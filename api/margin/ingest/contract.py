"""Schema-drift detection — doc 04's `Contract`.

> Upstream CSV columns change without notice. The failure mode is silent: a
> renamed column reads as `NULL`, and the pipeline keeps running while quality
> rots.
>
> Violation **fails the run loudly and writes nothing.** A partially-ingested
> snapshot is worse than a stale one, because stale is detectable by the
> freshness monitor and partial is not.

Three properties, and the second is the one that makes this worth having:

1. **It fails before anything is written.** `check` runs on the parsed rows of
   a batch and raises; the caller has not begun its transaction's inserts, so
   the batch is atomic by construction rather than by a rollback.
2. **It reports what changed, not that something changed.** A contract failure
   whose message is "contract violation" costs an engineer the same hour every
   time. `Violation.as_dict()` names the missing columns, the unexpected ones,
   the observed row count against the expected range and the per-column null
   rate against its ceiling — which is usually enough to tell an upstream
   rename from our own regression without opening the file.
3. **It is checked in CI against a recorded fixture.** doc 04: "so an upstream
   change is distinguishable from our own regression." The fixtures live in
   `tests/fixtures/` and the contract is asserted against them, so a change to
   our parser that breaks the contract fails in CI with no network at all.

**`extra` columns are a warning, not a failure.** An upstream that *adds* a
column has not broken anything we read, and failing on it means every harmless
upstream improvement stops the pipeline. A *missing* required column is a
failure, because something we read is now empty and no query will say so.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping, Sequence
from typing import Any


class ContractViolation(RuntimeError):
    """Raised by `Contract.check`. Permanent: doc 04 gives contract violation
    as a no-retry failure, because the next attempt reads the same file."""

    def __init__(self, source_key: str, report: dict[str, Any]) -> None:
        super().__init__(f"{source_key}: {report['summary']}")
        self.source_key = source_key
        self.report = report


@dataclasses.dataclass(frozen=True, slots=True)
class Contract:
    """What a source's rows must look like.

    `row_count_range` is inclusive at both ends and either end may be `None`.
    An upper bound matters as much as a lower one: doc 04's snapshot-diffing
    note says a diff that suddenly touches 80 % of rows means the format
    changed, and a row count that doubles says the same thing earlier.
    """

    source_key: str
    required: frozenset[str]
    row_count_range: tuple[int | None, int | None] = (None, None)
    null_rate_max: Mapping[str, float] = dataclasses.field(default_factory=dict)
    #: Columns that may be absent without complaint. Named rather than inferred
    #: from `required`, so an optional column is a decision in the contract and
    #: not the absence of one.
    optional: frozenset[str] = frozenset()

    def observe(self, rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """Measure a batch against the contract without raising.

        Separate from `check` so that the measurement can be reported on a
        healthy run too — doc 04 asks for the column set to be verified "on
        every run", and a check that only speaks when it fails produces no
        record that it ran.
        """
        n = len(rows)
        present: set[str] = set()
        for row in rows:
            present.update(row.keys())
        missing = sorted(self.required - present)
        extra = sorted(present - self.required - self.optional)

        nulls: dict[str, float] = {}
        if n:
            for column, ceiling in self.null_rate_max.items():
                empty = sum(
                    1
                    for row in rows
                    if row.get(column) is None or str(row.get(column)).strip() == ""
                )
                nulls[column] = round(empty / n, 4)
                del ceiling  # compared in `check`; measured here
        lo, hi = self.row_count_range
        count_ok = (lo is None or n >= lo) and (hi is None or n <= hi)

        breached = {
            column: rate
            for column, rate in nulls.items()
            if rate > self.null_rate_max[column]
        }
        failures: list[str] = []
        if missing:
            failures.append(f"missing columns {missing}")
        if not count_ok:
            failures.append(f"row count {n} outside {lo}..{hi}")
        for column, rate in sorted(breached.items()):
            failures.append(
                f"{column} null rate {rate} above {self.null_rate_max[column]}"
            )

        return {
            "source_key": self.source_key,
            "rows": n,
            "missing": missing,
            "extra": extra,
            "null_rates": nulls,
            "null_rate_breaches": breached,
            "row_count_ok": count_ok,
            "ok": not failures,
            "summary": "; ".join(failures) if failures else "contract satisfied",
        }

    def check(self, rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """Measure, and raise `ContractViolation` if the batch fails.

        Returns the same report `observe` does, so a caller that wants the
        measurement on a healthy run gets it from the call that enforces it
        rather than making the measurement twice.
        """
        report = self.observe(rows)
        if not report["ok"]:
            raise ContractViolation(self.source_key, report)
        return report
