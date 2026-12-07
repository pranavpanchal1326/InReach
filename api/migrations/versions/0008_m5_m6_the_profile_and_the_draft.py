"""M5 and M6 — four columns, one audit verb, and nothing else.

Appendix B already carried `profile`, `candidate_score`, `draft`,
`draft_sentence`, `draft_binding` and `gate_result` from migration 0001, for
the reason §10.1 principle 5 gives: the owner column is the expensive
retrofit, so every per-user table was created with `user_id` on it before
anything used it. So these two milestones add almost no schema — which is the
intended outcome and worth saying rather than passing over, because it is the
evidence that the sequencing argument in §10.1 was right.

What they *do* add is four places to put things the specification requires an
answer for and the schema had nowhere to hold. Each is justified below against
the line that asks for it; a column with no such line did not get added.

## 1. `draft.subject`

docs/06 generates the subject line **separately** from the body, with its own
rules ("2–6 words, lowercase acceptable, no colon-clickbait"), because its
failure modes differ from the body's. Appendix B's `draft` has `state`,
`model` and three timestamps and no subject, and `outbox` — which is where a
subject would otherwise have to live — does not have one either. A generated
artefact the system cannot store is an artefact it does not really generate.

Nullable, because the Don't-Send refusal (docs/06 ②) is a `draft` row with no
sentences and no subject, and a `NOT NULL DEFAULT ''` would make "refused" and
"subject is the empty string" the same row.

## 2. `draft.evidence`

§7.9, on a rejected draft: "It is stored with the gate that failed, **its
inputs** and its outputs." The inputs to generation are the selected facts and
the four term scores that selected them (docs/06 ①). Two consumers need them
and neither can recompute them:

- docs/06's UI contract item 4 — "the evidence set, **including the facts that
  were considered and not used**, so a user can pull one in manually". The
  not-used half exists nowhere else by construction.
- §7.12's replay. Recomputing the selection at review time reads today's
  ledger, and the ledger is append-only but not frozen: a fact asserted after
  the draft was written would appear in a report of what the generator was
  handed. That is a forensics surface that lies.

`'{}'::jsonb` rather than `NULL` for the same reason `gate_result.detail` is
below: every reader can then treat it as an object.

## 3. `draft.regenerations`

docs/06: "On gate failure, regenerate at most twice... After two failures the
draft goes to `blocked`." That is a counter, and the two candidates for
holding it are both wrong. `work_item.attempts` counts *errors* — a leased row
that raised — and a gate rejection is a successful handler run, so reusing it
would conflate "the model wrote something unsendable twice" with "Postgres was
unreachable twice". A `work_item.payload` field survives only as long as the
row, and §9.11's retention job ages the queue; the draft outlives it, and S6
has to be able to say *this draft was attempted three times and then blocked*
long afterwards.

Capped at 2 by a CHECK rather than by the loop that increments it, so the
two-strikes rule is a property of the database and not of one function.

## 4. `gate_result.detail`

docs/06's UI contract item 2 — "gate results: every verdict, **with the
offending span for failures**". `score` and `threshold` cannot carry a span, a
blocklist hit, or which sentence failed entailment, and the regeneration
feedback docs/06 specifies is made of exactly those:

    gate=phrase_blocklist  hit="excited about the opportunity"
    gate=nli  sentence=2  entail=0.41  fact="raised $4M seed"

Targeted feedback is the whole claim of that section ("targeted feedback
converges; *try again, be more human* does not"), so the detail it is built
from has to be durable rather than a log line.

It also carries the **provider** that returned the verdict. G6 and G8 are both
behind a provider protocol (§7.6's `rerank_provider` set the precedent, and
`EMBED_PROVIDER` the precedent for the default being the offline one), and G8
in particular is only meaningful relative to its scorer: §8.11 measured the
*same gate* at AUC 0.955 with an independent scorer and AUC 1.000 with one
from the generator's family, and called the second reading false. A stored G8
verdict that does not name its scorer is therefore not interpretable. Putting
it in `detail` rather than in a column of its own keeps it beside the span and
the threshold it belongs with.

## 5. `audit_log.action` gains `profile_correction`

§9.10's vocabulary is a closed list of *kinds* of action, "deliberately small
so that a reader can hold it". One verb is added and the test is the one §9.10
applies: would a reader reconstructing a complaint need it? §11.8 is about a
wrong claim having been sent in somebody's name, and the first question is
whether the system cited a résumé the user had already corrected. The
correction is the event that answers it, and `profile.updated_at` cannot: the
new version is a *new row*, so the old one's timestamp is the moment it was
written, not the moment it was superseded.

Draft `hold` deliberately gets no verb. `approve` is already in the
vocabulary because approval is the act that authorises a send; declining to
send is not a disclosure, and §9.10's own argument is that a log recording
everything is one nobody reads.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── 1. the draft's three missing columns ────────────────────────────
    op.add_column("draft", sa.Column("subject", sa.Text(), nullable=True))
    op.add_column(
        "draft",
        sa.Column(
            "evidence",
            sa.dialects.postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.add_column(
        "draft",
        sa.Column(
            "regenerations",
            sa.SmallInteger(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )
    op.create_check_constraint(
        "regenerations_range",
        "draft",
        "regenerations >= 0 AND regenerations <= 2",
    )

    # ── 2. the gate's verdict detail ────────────────────────────────────
    op.add_column(
        "gate_result",
        sa.Column(
            "detail",
            sa.dialects.postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )

    # ── 3. one audit verb ───────────────────────────────────────────────
    # Dropped by its raw name for the reason migration 0007 records: 0001
    # created it through `op.f()`, so it is `ck_audit_log_action`, and 0007
    # recreated it as `ck_audit_log_action` again via `create_check_constraint`
    # with the short name — which the naming convention prefixes. Both are the
    # same string; naming it raw here is what keeps that true.
    op.execute("ALTER TABLE audit_log DROP CONSTRAINT ck_audit_log_action")
    op.create_check_constraint(
        "action",
        "audit_log",
        "action IN ('send','approve','mailbox_connect','mailbox_revoke','erasure',"
        "'forensics_view','sending_setting_change','retention_delete',"
        "'login','export','account_delete','er_decision','unsubscribe',"
        "'profile_correction')",
    )

    # ── 4. the two queues these milestones read ─────────────────────────
    #
    # `GET /queue?state=review` is Appendix C's route and `ix_draft_user_id_state`
    # (migration 0001) already serves it. What has no index is the question the
    # *cascade* asks — "which of this user's unsent drafts were written against
    # a superseded profile" — which is a scan of their drafts filtered on
    # `profile_id`, and it runs on every correction.
    op.create_index(
        "ix_draft_user_id_profile_id",
        "draft",
        ["user_id", "profile_id"],
        postgresql_where=sa.text("state IN ('generating','gating','review','held')"),
    )


def downgrade() -> None:
    raise RuntimeError(
        "Migrations are forward-only (BLUEPRINT.md §11.13). "
        "Restore from a backup (§9.9) and roll forward."
    )
