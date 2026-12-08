"""M9 — Replies. Six columns on `message`, two on `thread`, one predicate,
one audit verb, and a vocabulary reconciled.

Appendix B carried `thread`, `message` and `outreach_event` from migration
0001, and `mailbox.history_id` and `mailbox.last_polled_at` with them — §11.4's
polling cursor was in the schema before anything polled. So M9, like M8, is
almost no schema. What it adds is what §11.4 names and the tables had nowhere
to hold.

## 1. The classification vocabulary, reconciled

Migration 0001 wrote `message.classification IN ('positive','referral',
'decline','later','auto_reply','bounce','unclear')`. §11.4's table names seven
classes and **four of the names differ**: `interested`, `not_now`,
`wrong_person`, `rejection`, `unsubscribe`. Two of those — `wrong_person` and
`unsubscribe` — have no slot at all, and `unsubscribe` is the one §11.5 turns
into a `suppression` write, so a classifier that cannot *say* it is a
compliance hole rather than a naming quibble.

This migration takes §11.4's seven as the vocabulary, because Part XI was
written after Appendix B and is the more specific document, and **keeps the two
of 0001's that §11.4 lacks**:

| 0001 | this migration | why |
|---|---|---|
| `positive` | `interested` | §11.4's name |
| `decline` | `rejection` | §11.4's name |
| `later` | `not_now` | §11.4's name |
| `referral`, `auto_reply` | unchanged | the two names already agree |
| `bounce` | kept | a DSN arrives **in the mailbox**; the poll must be able to name what it read without inventing a class for it |
| `unclear` | kept | the classifier must be able to abstain. §8.2's G23 has no eval set for these seven classes, and a model with no abstention would turn that unmeasured accuracy into confident wrong labels |
| — | `wrong_person`, `unsubscribe` | §11.4, absent from 0001 |

Nine, not seven, and the two extra are both abstentions-from-the-taxonomy
rather than additions to it.

**The rows are migrated before the constraint is swapped**, not after. Nothing
in this repository has ever received a reply, so the `UPDATE` is expected to
touch zero rows here — but a migration that assumes its own deployment's
emptiness is a migration that corrupts the first deployment that is not empty,
and the mapping above is exactly the data this file knows and a later operator
would have to reconstruct.

## 2. `message.references_header`

§11.4: "threading matches on `In-Reply-To` / `References`, **never** on
subject." `in_reply_to` is in 0001 and `References` is not, and the two are not
interchangeable: a client that rewrites `In-Reply-To` when a thread is forwarded
still carries the original id in `References`, and that chain is the only way
the match survives. Stored as the raw header, because the matcher's input is
what a forensic read needs — a parsed list would hide a malformed header behind
an empty one.

## 3. `message.from_address`

Who replied. Not derivable from the thread: the thread names the *person we
wrote to*, and the whole point of `wrong_person` and `referral` is that the
reply can come from, or be about, somebody else. It is also what §11.5's
free-text unsubscribe writes its `suppression` row against — the address that
asked to be removed, not the address we aimed at.

## 4. `message.provider_msg_id`

Gmail's own id, with a unique partial index on it. This is what makes the poll
idempotent: `historyId` polling re-delivers, the five-minute cadence overlaps a
slow tick, and §7.11's `dedupe_key` cannot help because the work item is per
*mailbox*, not per message. Without this column a redelivered history page
classifies the same reply twice and chains the same referral twice.

## 5. `message.classifier`, `message.confidence`, `message.classified_at`

G23, in three columns: "reply classification accuracy unknown … needs ~200
labelled replies, which do not exist until M9 has run." They do not exist after
M9 has run either, unless M9 records *which* classifier said what and how
surely — so this is the column set that makes the eval G23 asks for possible
later, rather than a second unmeasured claim now.

`confidence` is `CHECK 0..1`. `classified_at` is distinct from `received_at`
because the two answer different questions — when it arrived, and when (or
whether) anything looked at it.

## 6. `thread.snooze_until` and `thread.state = 'snoozed'`

§11.4's `not_now` action is "extract any stated timeframe → snooze and
resurface". With four states and no timestamp, a `not_now` reply is either
`open` — and the thread sits in the inbox view it was explicitly deferred out
of — or `closed`, which is the one state `mark_sent` refuses to reopen. Neither
is a snooze.

## 7. `was_referred_by`, and why a referral is a fact

§11.4's chain ends "generate a draft **whose warrant is the referral itself**",
and §7.9's gate stack will not pass a sentence that is not bound to a row in
the ledger. So the referral has to *be* a fact, with the reply as its source
and the referrer's own sentence as its `evidence_span`. A warrant that is not in
`fact` cannot be bound, and an unbound sentence cannot be sent — which means
"the warrant is the referral" is a statement about this table or it is nothing.

Multi-valued: two people may refer the same person, and the second referral is
corroboration rather than a contradiction of the first. Its survivorship rule
is `most_recent`, which carries no tier order — and `first_party` is
deliberately **left out** of `facts.SOURCE_TIER`, so it falls to
`UNKNOWN_TIER`, last in every order. That is the correct direction: a stranger's
say-so in an email must never outrank the registry on a predicate they both
touch, and the failure mode of the missing map entry is "this source does not
win".

## 8. One audit verb — `referral_recorded`

§9.10's vocabulary is the acts a complaint could be about. Creating a `person`
row for a third party who never wrote to us, because somebody else named them,
is squarely one of those — it is the only path in this system by which a
person enters the corpus on the strength of one sentence in one email.
"""

from __future__ import annotations

from typing import Final

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str = "0009"
branch_labels = None
depends_on = None

#: §11.4's seven, plus the two abstentions the docstring argues for.
CLASSES: Final[tuple[str, ...]] = (
    "interested",
    "not_now",
    "referral",
    "wrong_person",
    "rejection",
    "auto_reply",
    "unsubscribe",
    "bounce",
    "unclear",
)

#: 0001's name -> §11.4's. Applied to the rows before the constraint moves.
RENAMED: Final[dict[str, str]] = {
    "positive": "interested",
    "decline": "rejection",
    "later": "not_now",
}

THREAD_STATES: Final[tuple[str, ...]] = ("open", "replied", "snoozed", "closed", "bounced")


def upgrade() -> None:
    # ── 1. the vocabulary ───────────────────────────────────────────────
    # Rows first, constraint second. The old CHECK still permits the old
    # names while the UPDATE runs, and the new one is created against data
    # that already satisfies it.
    for old, new in RENAMED.items():
        op.execute(f"UPDATE message SET classification = '{new}' WHERE classification = '{old}'")
    # Dropped by its raw name, for the reason migrations 0007, 0008 and 0009
    # all record: 0001 created it through `op.f()`, and the naming convention
    # prefixes the short name to the same string.
    op.execute("ALTER TABLE message DROP CONSTRAINT ck_message_classification")
    op.create_check_constraint(
        "classification",
        "message",
        "classification IS NULL OR classification IN ("
        + ", ".join(f"'{c}'" for c in CLASSES)
        + ")",
    )

    # ── 2-5. what the poll and the classifier need to record ────────────
    op.add_column("message", sa.Column("references_header", sa.Text(), nullable=True))
    op.add_column("message", sa.Column("from_address", sa.Text(), nullable=True))
    op.add_column("message", sa.Column("provider_msg_id", sa.Text(), nullable=True))
    op.add_column("message", sa.Column("classifier", sa.Text(), nullable=True))
    op.add_column("message", sa.Column("confidence", sa.REAL(), nullable=True))
    op.add_column("message", sa.Column("classified_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        "confidence_range", "message", "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)"
    )
    # The idempotency of the poll, in one index. Partial, because every
    # outbound row has a NULL here and a total unique index would admit
    # exactly one of them.
    op.create_index(
        "ix_message_provider_msg_id",
        "message",
        ["provider_msg_id"],
        unique=True,
        postgresql_where=sa.text("provider_msg_id IS NOT NULL"),
    )
    # The thread view reads a conversation in order; `received_at` is the
    # order and `thread_id` is the conversation.
    op.create_index("ix_message_thread_received", "message", ["thread_id", "received_at"])

    # ── 6. the snooze ───────────────────────────────────────────────────
    op.add_column("thread", sa.Column("snooze_until", sa.DateTime(timezone=True), nullable=True))
    op.execute("ALTER TABLE thread DROP CONSTRAINT ck_thread_state")
    op.create_check_constraint(
        "state", "thread", "state IN (" + ", ".join(f"'{s}'" for s in THREAD_STATES) + ")"
    )
    # A snoozed thread that nothing resurfaces is a thread that was silently
    # dropped, so the sweep that resurfaces them gets an index rather than a
    # sequential scan over every conversation the user has ever had.
    op.create_index(
        "ix_thread_snoozed",
        "thread",
        ["snooze_until"],
        postgresql_where=sa.text("state = 'snoozed'"),
    )

    # ── 7. the referral predicate's survivorship rule ───────────────────
    # §7.3: a predicate with no rule cannot be resolved later, and
    # `facts.Claim` raises on a predicate that is not in the vocabulary. Both
    # halves are needed; this is the schema half.
    op.execute(
        "INSERT INTO survivorship_rule (predicate, strategy, tier_order) "
        "VALUES ('was_referred_by', 'most_recent', NULL) "
        "ON CONFLICT (predicate) DO NOTHING"
    )

    # ── 8. one audit verb ───────────────────────────────────────────────
    op.execute("ALTER TABLE audit_log DROP CONSTRAINT ck_audit_log_action")
    op.create_check_constraint(
        "action",
        "audit_log",
        "action IN ('send','approve','mailbox_connect','mailbox_revoke','erasure',"
        "'forensics_view','sending_setting_change','retention_delete',"
        "'login','export','account_delete','er_decision','unsubscribe',"
        "'profile_correction','send_blocked','referral_recorded')",
    )


def downgrade() -> None:
    raise RuntimeError(
        "Migrations are forward-only (BLUEPRINT.md §11.13). "
        "Restore from a backup (§9.9) and roll forward."
    )
