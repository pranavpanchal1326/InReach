"""M8 — Delivery. Seven columns on `outbox`, two indexes, one audit verb.

Appendix B already carried `outbox`, `thread`, `message`, `suppression` and
`email_pattern` from migration 0001, for the reason §10.1 principle 5 gives.
So M8 is almost no schema either — and what it adds is, column by column,
something §7.10 names and the table had nowhere to hold.

## 1. `outbox.payload`

§7.10's own table has it and migration 0001's `outbox` does not. It is not
convenience: the idempotency key is `sha256(draft_id || recipient ||
body_hash)`, so the bytes that were hashed have to be the bytes that are sent,
and the only way to guarantee that is to render once, store the rendering, and
send *that*. Re-rendering at send time would mean a draft edited, a signature
changed or a template re-saved between approval and the tick produces a
message whose body no longer matches the key that was meant to make it
unique — which is exactly the retry-sends-twice failure the key exists to
prevent.

It also makes `uncertain` adjudicable. §7.10: a human decides whether an
ambiguous send happened. They cannot do that without seeing what was sent.

## 2. `outbox.last_error`

§7.10's table, again. The SMTP or API refusal, kept beside the row it refused:
`work_item.last_error` holds the *handler's* failure and is aged out by §9.11's
retention job, while this is the delivery outcome and outlives the queue.

## 3. `outbox.not_before`

The soft-bounce ladder is in §7.10's taxonomy — "retry once after 24 h",
"retry after 15 min, up to 3 times" — and nothing in the schema could express
*later*. Without it a greylisted message is either retried immediately (which
is what greylisting punishes) or dropped.

`work_item.not_before` is the wrong place for the same reason `last_error` is:
a retry scheduled 24 hours out must survive the queue row being pruned.

## 4. `outbox.sent_at`

Distinct from `created_at`, and the distinction is load-bearing twice.
§7.10's per-domain token bucket is "1 message per domain per 6 h, 3/day" —
a window over the moment of *delivery*, not of approval, and a batch approved
at nine and sent through the afternoon would be rate-limited against the wrong
clock. And §11.9's reply-rate denominator is messages that left, not messages
that were queued.

## 5. `outbox.recipient_domain`, generated

`GENERATED ALWAYS AS … STORED`, for the reason §7.6 gave for `company.search`:
a derived value that a writer can forget is a derived value that is wrong in
production. The per-domain bucket reads it on every send, and it is the key of
the bounce taxonomy's domain-level action ("mark the domain dead; suppress
every address at it").

The address *hash* is deliberately **not** a generated column beside it, and
the reason is a volatility one worth recording rather than discovering twice:
`convert_to(text, name)` is `STABLE`, not `IMMUTABLE`, so Postgres refuses it
in a generation expression, and the alternatives — `decode(…, 'escape')`, or a
cast through `bytea` — are either wrong for non-ASCII addresses or not
permitted on a text column at all. `margin.account.consent.address_hash` is
the one definition of that hash and SQL that needs it computes it in a `WHERE`
clause, where a stable function is allowed.

## 6. `outbox.bounce_class` and `outbox.dsn_status`

§7.10's taxonomy table has six classes and each one implies a different
action — decrement a pattern, kill a domain, retry once, retry thrice, stop all
sending, suppress permanently. A `state = 'bounced'` row that does not say
*which* cannot drive any of them, and the pattern-weight decrement §7.10 calls
"the 10× part" is precisely the one that needs the class.

`dsn_status` is the enhanced status code (`5.1.1`) the class was derived from,
kept because the derivation is a mapping this repository wrote and the raw
code is the evidence for it. A taxonomy whose inputs are discarded cannot be
re-derived when it turns out to be wrong.

The CHECK is on the class rather than on the code: the codes are RFC 3463's
and open-ended, the classes are ours and closed.

## 7. `audit_log.action` gains `send_blocked`

§10.2's M8 exit test is "`send.blocked` entries in `audit_log` for every real
address attempted", and §9.10's vocabulary had only `send`. The verb is
`send_blocked` rather than `send.blocked` because the column's CHECK is a
closed list of identifiers and the dotted form would not pass it; the subject
carries which guard refused and why, the same shape migration 0007 chose for
`er_decision`.

It passes §9.10's own test for admitting a verb — *would a reader
reconstructing a complaint need it?* — in the strongest possible way. The
complaint this product is most exposed to is "you emailed a real founder from
a development checkout", and these rows are the evidence that the guard held.
A log that records only the sends that happened cannot answer it.

## What is *not* here

No `send_attempt` table. `attempts` plus `last_error` plus the `audit_log`
rows answer every question a per-attempt table would, and §9.2's 500 MB is
already over budget by G30's measurement — a table whose rows are one line of
text each is not where that budget should go.

No per-domain bucket table. The bucket is a `count(*)` over
`(recipient_domain, sent_at)` with an index serving it, which is the same
answer a bucket table would hold and cannot drift from the sends it counts.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels = None
depends_on = None

#: The generated expression, kept as a constant so the model declaration and
#: the migration cannot disagree about it (migration 0006's precedent).
RECIPIENT_DOMAIN = "lower(split_part(recipient, '@', 2))"

#: §7.10's six classes, as this repository names them. Closed, because the
#: action each implies is written down against this exact list.
BOUNCE_CLASSES = (
    "hard_user",
    "hard_domain",
    "soft_mailbox",
    "soft_greylist",
    "block_reputation",
    "complaint",
)


def upgrade() -> None:
    # ── 1–4, 6. the five plain columns ──────────────────────────────────
    op.add_column(
        "outbox",
        sa.Column(
            "payload",
            sa.dialects.postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.add_column("outbox", sa.Column("last_error", sa.Text(), nullable=True))
    op.add_column(
        "outbox",
        sa.Column(
            "not_before",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.add_column("outbox", sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("outbox", sa.Column("bounce_class", sa.Text(), nullable=True))
    op.add_column("outbox", sa.Column("dsn_status", sa.Text(), nullable=True))
    op.create_check_constraint(
        "bounce_class",
        "outbox",
        "bounce_class IS NULL OR bounce_class IN ("
        + ", ".join(f"'{c}'" for c in BOUNCE_CLASSES)
        + ")",
    )

    # ── 5. the generated one ────────────────────────────────────────────
    op.execute(
        "ALTER TABLE outbox ADD COLUMN recipient_domain text "
        f"GENERATED ALWAYS AS ({RECIPIENT_DOMAIN}) STORED"
    )

    # ── the two questions the send path asks on every tick ──────────────
    #
    # `ix_outbox_state` (migration 0001) is `(state, created_at)` and serves
    # "what is in flight". Neither of these is answerable from it: claiming
    # needs `not_before` in the index or every deferred row is read and
    # discarded, and the per-domain bucket needs the domain.
    op.create_index(
        "ix_outbox_ready",
        "outbox",
        ["not_before", "outbox_id"],
        postgresql_where=sa.text("state IN ('queued','leased')"),
    )
    op.create_index(
        "ix_outbox_domain_sent",
        "outbox",
        ["recipient_domain", "sent_at"],
        postgresql_where=sa.text("sent_at IS NOT NULL"),
    )

    # ── 7. one audit verb ───────────────────────────────────────────────
    # Dropped by its raw name, for the reason migrations 0007 and 0008 both
    # record: 0001 created it through `op.f()` and the recreations use the
    # short name, which the naming convention prefixes to the same string.
    op.execute("ALTER TABLE audit_log DROP CONSTRAINT ck_audit_log_action")
    op.create_check_constraint(
        "action",
        "audit_log",
        "action IN ('send','approve','mailbox_connect','mailbox_revoke','erasure',"
        "'forensics_view','sending_setting_change','retention_delete',"
        "'login','export','account_delete','er_decision','unsubscribe',"
        "'profile_correction','send_blocked')",
    )


def downgrade() -> None:
    raise RuntimeError(
        "Migrations are forward-only (BLUEPRINT.md §11.13). "
        "Restore from a backup (§9.9) and roll forward."
    )
