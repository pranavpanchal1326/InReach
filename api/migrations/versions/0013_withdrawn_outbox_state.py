"""P1.9 — an approval can be taken back while its letter is still queued.

`docs/23-release-readiness-gaps.md` P1.9: the approval and its outbox row commit
together, `ck_outbox_state` had no state for "withdrawn by the sender", and so
the window between approving and the next tick was real and unusable. This
migration adds that state, and nothing else.

## Why a new state and not `suppressed`

`suppressed` means the platform declined to send: an unsubscribe, or a reply
that cancelled a queued follow-up (§11.4). A withdrawal is the sender changing
their mind. §9.10's question — what was decided, by whom, and when — has a
different answer for each, and folding them together would put letters nobody
objected to into the suppression count.

## Why only from `queued`

`POST /outbox/{id}/withdraw` moves `queued → withdrawn` in one
`UPDATE … WHERE state = 'queued'`, and the send handler's claim moves
`queued → leased` the same way under `FOR UPDATE SKIP LOCKED`, so exactly one
of them wins. A leased letter may already be on the wire; withdrawing it would
be a promise the product cannot keep.

## What reads it

- `outbox.claim` selects `queued` only, so a withdrawn row is never sent.
- `deliver.guard.CONTACT_STATES` does not include it, so it does not count
  toward §11.7's lifetime cap: nothing reached the person.
- Re-approving the same text revives the row — its idempotency key is the
  content hash, so the same letter is the same row — and approving edited text
  writes a new one.
"""

from __future__ import annotations

from alembic import op

revision: str = "0013"
down_revision: str = "0012"
branch_labels = None
depends_on = None

#: Migration 0001's seven, in its order, and the one this adds.
STATES = (
    "queued",
    "leased",
    "sent",
    "bounced",
    "suppressed",
    "uncertain",
    "failed",
    "withdrawn",
)


def upgrade() -> None:
    # Named raw, as 0007 does for `ck_audit_log_action`: the naming convention
    # would prefix `ck_outbox_` a second time to a name 0001 already prefixed.
    op.execute("ALTER TABLE outbox DROP CONSTRAINT ck_outbox_state")
    listed = ",".join(f"'{s}'" for s in STATES)
    op.create_check_constraint("state", "outbox", f"state IN ({listed})")


def downgrade() -> None:
    # Forward-only (§11.13). A downgrade would have to decide what a withdrawn
    # row becomes, and every answer — `queued` sends it, `suppressed` misreports
    # it — is worse than restoring from a backup.
    raise RuntimeError(
        "Migrations are forward-only (BLUEPRINT.md §11.13). "
        "Restore from a backup (§9.9) and roll forward."
    )
