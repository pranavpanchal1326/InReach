"""M10 — Operate. Two tables: the tombstone that makes erasure survive
re-ingestion, and the alert episode that makes four conditions pageable once.

§10.2's M10 row asks for five things. Three of them need no schema at all —
the retention job has run nightly since M9 (§9.11), the six-number dashboard
is a query over tables that already exist (§9.3), and the four legal documents
are files. Two of them do, and both for the same reason: a *claim* about
operating a system is only true if the database can be asked.

## 1. `person_tombstone` — erasure that re-ingestion cannot undo

§9.6: "`DELETE /person/{id}` cascades to facts, drafts and embeddings, **and
writes a tombstone so re-ingestion cannot resurrect the record**." The
sentence after it says why it is in the schema rather than in a runbook:

> Without it, erasure is undone by the next ingestion run, which would be a
> compliance failure that looks like a bug.

That is exactly what would happen here. `corpus._land_person` resolves a
person on `(company_id, lower(name))` — G7 leaves person-level ER open, so a
name scoped to one company's affiliation *is* the identity — and the DPIIT and
YC adapters re-land the same founders on every run. An erasure with no
tombstone survives until the next cadence fires, which for `rss_funding` is
one hour.

**The tombstone stores one hash and no personal data.** `identity_sha256` is
`sha256(company_id || 0x1f || lower(name))`, which is the key `_land_person`
already resolves on, so the guard is an index lookup on a value the landing
path can compute from what it is holding. Three things are deliberately *not*
columns:

- **the name.** A tombstone that recorded what was erased would be a second
  copy of it, which is §11.11's argument about `audit_log`'s hashed subject
  applied to the table whose whole purpose is forgetting.
- **the company.** A company is not a data principal and `company_id` is not
  personal data in itself — but a one-founder company plus an erasure date is
  a re-identification, and the hash needs no help from it.
- **the address.** `suppression.address_sha256` already exists, already holds
  a hash rather than an address, and already has `'erasure'` in its `reason`
  CHECK from migration 0001. Erasure writes there instead of duplicating the
  column here, which is also what keeps the send-side guard
  (`assert_sendable`) honouring an erasure without being taught about one.

`removed jsonb` is the per-table count of what the cascade took. It is the
only evidence left that the erasure did anything, since the rows it counts are
gone and the audit row records the act rather than its extent.

**The honest limit, recorded here because the table cannot enforce it:** the
guard is exact on `(company, lower(name))`. A source that re-lands the same
founder at the same company under a different spelling — "R. Mehta" for "Rohan
Mehta" — creates a new identity hash and is not refused. Fuzzy matching here
would be person-level ER (G7, open) performed inside a privacy guarantee,
where its false positives would delete somebody else. The narrower guard that
can be stated exactly is the right one; the gap is in the exit report.

## 2. `alert_event` — four conditions, one open episode each

§9.4 names four conditions and gives each a severity and an action, and the
paragraph under the table is the design constraint:

> Only four conditions page, because an alert nobody acts on trains people to
> ignore alerts.

A condition evaluated every twenty minutes and reported every time is an alert
nobody acts on by the second day. So an alert here is an **episode**: it opens
when the condition becomes true, it closes when the condition becomes false,
and the partial unique index `ux_alert_event_one_open_per_key` makes a second
open episode for the same key impossible at the database level rather than by
the evaluator being careful.

`observed_by` records which reader saw it, and that column exists because of
one condition in particular. "No successful tick in 2 h" cannot be observed
from inside the tick — the tick is the thing that is not happening — so it is
recorded by whichever reader was running at the time, and a column that says
`tick` for three conditions and `reader` for the fourth is the shape of that
asymmetry rather than a note about it.

`detail jsonb` holds the numbers the condition was true *of*: the domain that
blocked, how many `uncertain` rows, how stale the tick was. Aggregates and
identifiers of our own, never a recipient — `alert_event` is read by an
operator and echoed into a public CI job summary (`.github/workflows/tick.yml`),
and a row that can be echoed safely is a row that holds no address.

## 3. Two retention rules, so §9.7's table stays complete

`handlers.retain.RULES` asserts that it considered every rule it declares, and
§9.11's claim is that the policy is *executed*. A new table with no stated
lifetime would quietly falsify both, so this migration's companion commit adds
two rows to that list and neither is a judgement call:

- `alert_event`, resolved episodes only, 30 days — §9.7's "events and traces".
  A *firing* episode is never deleted by age; an alert that ages out of its own
  existence while still true is the failure mode §9.11 is about.
- `person_tombstone`, **permanent**. A tombstone with an expiry is an erasure
  with an expiry.

## 4. No new audit verb, and that is deliberate

§9.10's vocabulary already carries `erasure` (migration 0001) and
`retention_delete`. An alert is not an act by an actor — nobody did it, and
§9.10's list is "the acts a complaint could be about" — so it belongs in its
own table and not in the audit log. The erasure route writes `erasure`, which
is the verb that was reserved for it ten migrations before anything could
write one.
"""

from __future__ import annotations

from typing import Final

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0011"
down_revision: str = "0010"
branch_labels = None
depends_on = None

#: §9.4's four, in the document's own order. `margin.ops.alerts.CONDITIONS`
#: is driven from the same four keys and `tests/test_m10_alerts.py` asserts
#: the two agree — a fifth condition added in one place and not the other is
#: the failure mode a closed vocabulary in the database exists to catch.
ALERT_KEYS: Final[tuple[str, ...]] = (
    "reputation_block",
    "uncertain_outbox",
    "tick_stale",
    "source_failing",
)

#: §9.4's severities. No `low`: the table's whole point is that everything
#: below `medium` is a dashboard number and not an alert.
SEVERITIES: Final[tuple[str, ...]] = ("critical", "high", "medium")

#: Who recorded the episode. See the docstring's §2 for why this is a column.
OBSERVERS: Final[tuple[str, ...]] = ("tick", "reader", "drill")

#: How an erasure request arrived. §11.10's fourth document promises a route
#: "reachable without an account", and §9.6's route is in Appendix C's
#: recipient block — so the channel is part of the record of honouring it.
CHANNELS: Final[tuple[str, ...]] = ("capability", "operator", "drill")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def upgrade() -> None:
    # ── 1. the tombstone ────────────────────────────────────────────────
    op.create_table(
        "person_tombstone",
        sa.Column(
            "tombstone_id",
            sa.UUID(as_uuid=False),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        # `sha256(company_id || 0x1f || lower(name))` — the key
        # `corpus._land_person` resolves on, and nothing else.
        sa.Column("identity_sha256", sa.String(length=64), nullable=False),
        sa.Column("requested_via", sa.Text(), nullable=False),
        sa.Column(
            "erased_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "removed",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.CheckConstraint(
            _in("requested_via", CHANNELS), name=op.f("ck_person_tombstone_requested_via")
        ),
        sa.PrimaryKeyConstraint("tombstone_id", name=op.f("pk_person_tombstone")),
        # Unique rather than merely indexed: a second erasure request for the
        # same person is not a second erasure, and the writer upserts on this
        # constraint so a repeated request is idempotent instead of a 500 on a
        # route a stranger can call.
        sa.UniqueConstraint("identity_sha256", name="uq_person_tombstone_identity"),
    )

    # ── 2. the alert episode ────────────────────────────────────────────
    op.create_table(
        "alert_event",
        sa.Column("alert_id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("alert_key", sa.Text(), nullable=False),
        sa.Column("severity", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), server_default=sa.text("'firing'"), nullable=False),
        sa.Column("observed_by", sa.Text(), nullable=False),
        sa.Column(
            "detail",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "opened_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(_in("alert_key", ALERT_KEYS), name=op.f("ck_alert_event_key")),
        sa.CheckConstraint(_in("severity", SEVERITIES), name=op.f("ck_alert_event_severity")),
        sa.CheckConstraint("state IN ('firing','resolved')", name=op.f("ck_alert_event_state")),
        sa.CheckConstraint(
            _in("observed_by", OBSERVERS), name=op.f("ck_alert_event_observed_by")
        ),
        # The pairing, asserted by the schema: a resolved episode has an end
        # and a firing one does not. Without it a "resolved" row with no
        # `closed_at` would make every duration query silently wrong.
        sa.CheckConstraint(
            "(state = 'resolved') = (closed_at IS NOT NULL)",
            name=op.f("ck_alert_event_closed_matches_state"),
        ),
        sa.PrimaryKeyConstraint("alert_id", name=op.f("pk_alert_event")),
    )
    op.create_index(
        "ux_alert_event_one_open_per_key",
        "alert_event",
        ["alert_key"],
        unique=True,
        postgresql_where=sa.text("state = 'firing'"),
    )
    # The operator's question is "what happened last week", and the answer is
    # ordered by when each episode opened.
    op.create_index("ix_alert_event_opened_at", "alert_event", ["opened_at"], unique=False)


def downgrade() -> None:
    raise RuntimeError(
        "Migrations are forward-only (BLUEPRINT.md §11.13). "
        "Restore from a backup (§9.9) and roll forward."
    )
