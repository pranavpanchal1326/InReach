"""M11 — the lifetime cap's two indexes. No new tables, no new columns.

§11.7's cap — *two messages per recipient person, ever, across the platform,
unless they reply* — was a TODO in `retrieval/search.py` until now
(`docs/23-release-readiness-gaps.md` P1.2). Closing it needs no schema: the
count is `outbox` joined to `draft` on `draft_id`, filtered by
`draft.person_id`, and the reply is an `EXISTS` over `message` joined to
`thread` on `person_id`.

It needs **indexes**, and that is the whole of this migration.

## Why these two, and why they are not optional

The cap is read twice, and both readers are on paths with a latency budget:

1. `deliver.guard.assert_sendable` runs it once per send, inside the send's
   transaction, holding a lease.
2. `retrieval.search._NOT_SUPPRESSED` runs it as a correlated subquery **per
   candidate company**, inside both arms of the hybrid query, under a `LIMIT`.

Without an index on `draft(person_id)` the second one is a sequential scan of
`draft` per affiliation per candidate company. On the 150,000-company corpus of
G30 that is the difference between a query and an outage, and it is the kind of
regression a test suite whose `draft` table holds four rows cannot show.

`ix_outbox_draft_id` is the other half of the same join. `outbox` already has
five indexes and none is on `draft_id`: every existing reader comes at it by
`outbox_id`, by `state` or by `recipient_domain`, because until the cap existed
nothing asked *which outbox rows belong to this person's drafts*.

**Neither index is partial.** `ix_outbox_state` and `ix_outbox_domain_sent` are,
and that was right for them — they serve one state each. This join has to see
every contact-bearing state (`guard.CONTACT_STATES` is five of the seven), and
a partial index listing five values is a full index with a longer definition
and one more thing to keep in step with a constant in Python.

## What this migration deliberately does not do

It does not add a `contact_count` column to `person`. A denormalised counter
would be faster and would be wrong the first time a send is rolled back, an
erasure cascades, or a bounce is reclassified — and a cap that is wrong in the
permissive direction is an unwanted letter to a real person. The count is
derived, every time, from the rows that are the evidence.
"""

from __future__ import annotations

from alembic import op

revision: str = "0012"
down_revision: str = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_draft_person_id", "draft", ["person_id"])
    op.create_index("ix_outbox_draft_id", "outbox", ["draft_id"])


def downgrade() -> None:
    # Forward-only (§11.13), like every migration before it. Dropping these two
    # indexes would leave §11.7's cap correct and unusably slow, which is a
    # worse state than either keeping them or restoring.
    raise RuntimeError(
        "Migrations are forward-only (BLUEPRINT.md §11.13). "
        "Restore from a backup (§9.9) and roll forward."
    )
