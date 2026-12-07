"""m1 — the ingest and resolution schema

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-07

Four corrections and one seed, all of them things §7.3–§7.5 specify and
revision 0001 did not carry. Forward-only (§11.13); `downgrade()` raises.

**Why these are corrections and not new features.** Each one is a line in the
blueprint that the schema of record contradicted, and every one of them is
load-bearing for M1's exit test rather than for some later milestone:

1. `er_decision.decided_by` — §7.5's DDL has it; Appendix B had lost it. The
   review queue's output is a *labelled* pair, and a label with no author
   cannot be audited or weighted.
2. `er_decision.decision` — §7.5 names five values. 0001 allowed three, and
   the two it dropped are exactly the ones that distinguish a machine decision
   from a human one. That distinction is the training set.
3. `ingest_watermark.cursor` — §7.4 specifies `jsonb NOT NULL` because a
   resumable source needs an etag *and* a last-modified *and* a page at once.
   0001 made it nullable text, which can hold one of the three.
4. Two indexes blocking is about to depend on, and `last_run_at`, without
   which a source that runs hourly and succeeds monthly looks healthy.
5. `survivorship_rule`, seeded. §7.3 says two sources disagreeing is resolved
   "per field and recorded, never a silent overwrite". An empty rule table
   means the first disagreement either crashes or overwrites, and which of
   those happens is an implementation accident rather than a decision.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


#: §7.3's `survivorship_rule`, one row per predicate M1's extractors emit.
#:
#: The tier order is read left to right and the tiers are source *kinds*
#: (`margin.ingest.SOURCE_TIER`): a registry outranks a company's own site on
#: facts the registrar is the author of, and the company's own site outranks the
#: registry on facts the company is the author of. That asymmetry is the whole
#: reason this is a table of strategies rather than one global precedence list.
#:
#: `most_recent` is the right strategy wherever the world changes and both
#: sources are honest — a status, a headcount, a round. `highest_tier` is right
#: wherever one source is definitionally authoritative. `manual` is reserved for
#: predicates where a conflict means our *resolution* is wrong, not the data:
#: a company cannot be in two YC batches, so two values is a merge to review.
SURVIVORSHIP: tuple[tuple[str, str, tuple[str, ...] | None], ...] = (
    # ── registry is the author ────────────────────────────────────────────
    ("registered_as", "highest_tier", ("registry", "company_site", "aggregator", "press")),
    ("incorporated_on", "highest_tier", ("registry", "aggregator", "company_site", "press")),
    ("principal_activity", "highest_tier", ("registry", "aggregator", "company_site", "press")),
    ("registered_in_state", "highest_tier", ("registry", "company_site", "aggregator", "press")),
    ("registered_office", "highest_tier", ("registry", "company_site", "aggregator", "press")),
    ("registered_email_domain", "highest_tier", ("registry", "company_site", "aggregator")),
    ("dpiit_recognised", "highest_tier", ("registry",)),
    # ── the world changes; take the newest honest observation ─────────────
    ("has_status", "most_recent", None),
    ("authorised_capital", "most_recent", None),
    ("paidup_capital", "most_recent", None),
    ("last_filed_annual_return", "most_recent", None),
    ("team_size", "most_recent", None),
    ("is_hiring", "most_recent", None),
    ("employs", "most_recent", None),
    ("raised_round", "most_recent", None),
    ("in_the_news", "most_recent", None),
    ("has_open_role", "most_recent", None),
    # ── the company is the author of how it describes itself ─────────────
    ("has_website", "highest_tier", ("company_site", "registry", "aggregator", "press")),
    ("describes_itself_as", "highest_tier", ("company_site", "aggregator", "press", "registry")),
    ("uses_technology", "highest_tier", ("company_site", "aggregator", "press", "registry")),
    ("operates_in", "highest_tier", ("aggregator", "company_site", "press", "registry")),
    ("focus_sector", "highest_tier", ("registry", "aggregator", "company_site", "press")),
    ("located_in", "highest_tier", ("registry", "company_site", "aggregator", "press")),
    # ── a conflict here is a resolution bug, so a human looks ────────────
    ("yc_batch", "manual", None),
)


def upgrade() -> None:
    # ── 1 & 2 — er_decision ──────────────────────────────────────────────
    op.add_column("er_decision", sa.Column("decided_by", sa.Text(), nullable=True))

    # The naming convention in `models.Base.metadata` expands a bare name, so
    # the bare name is what both halves of a drop-and-recreate must use.
    op.drop_constraint("decision", "er_decision", type_="check")
    op.create_check_constraint(
        "decision",
        "er_decision",
        "decision IN ('auto_merge','pending','rejected','human_merge','human_split')",
    )
    op.create_check_constraint("pair_sorted", "er_decision", "left_id < right_id")
    op.create_check_constraint(
        "human_decisions_are_attributed",
        "er_decision",
        "(decision IN ('human_merge','human_split')) = (decided_by IS NOT NULL)",
    )

    # The review queue reads `WHERE decision = 'pending' ORDER BY score DESC`:
    # the most nearly-certain pair is the one worth a human's attention first.
    op.drop_index("ix_er_decision_decision", table_name="er_decision")
    op.create_index(
        "ix_er_decision_decision",
        "er_decision",
        ["decision", "score"],
        postgresql_where=sa.text("decision = 'pending'"),
    )
    op.create_index("ix_er_decision_left_id", "er_decision", ["left_id"])
    op.create_index("ix_er_decision_right_id", "er_decision", ["right_id"])

    # ── 3 — ingest_watermark.cursor becomes jsonb ────────────────────────
    #
    # There is one row in this table at this revision (the control plane's own
    # liveness marker, written by `margin.schedule.record_tick`) and its cursor
    # is a trace id. `USING` keeps it rather than dropping the column: an empty
    # liveness marker would make `/health` report a control plane that has
    # never ticked, which is the one thing §9.4 pages on.
    op.alter_column(
        "ingest_watermark",
        "cursor",
        type_=postgresql.JSONB(astext_type=sa.Text()),
        existing_type=sa.Text(),
        nullable=False,
        server_default=sa.text("'{}'::jsonb"),
        postgresql_using="""
            CASE WHEN cursor IS NULL THEN '{}'::jsonb
                 ELSE jsonb_build_object('trace', cursor)
            END
        """,
    )

    # ── 4 — the rest ─────────────────────────────────────────────────────
    op.add_column(
        "ingest_watermark",
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_entity_block_entity_id", "entity_block", ["entity_id"])

    # ── 5 — survivorship, seeded ─────────────────────────────────────────
    op.bulk_insert(
        sa.table(
            "survivorship_rule",
            sa.column("predicate", sa.Text()),
            sa.column("strategy", sa.Text()),
            sa.column("tier_order", postgresql.ARRAY(sa.Text())),
        ),
        [
            {"predicate": p, "strategy": s, "tier_order": list(t) if t else None}
            for p, s, t in SURVIVORSHIP
        ],
    )


def downgrade() -> None:
    raise RuntimeError(
        "Migrations are forward-only (BLUEPRINT.md §11.13). "
        "Restore from a backup (§9.9) and roll forward."
    )
