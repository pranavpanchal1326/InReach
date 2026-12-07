"""m1 — reversible merges

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-07

One column, one constraint, one index and one view. All four exist because
§7.5's closing paragraph is a requirement and not a hope:

> **Must not degrade.** Merging is reversible. `entity_merge` records the
> surviving and absorbed ids, and a split restores the absorbed entity with its
> facts intact — which is only possible because facts reference `entity_id` and
> nothing is ever deleted.

Read that carefully and it settles the design of the whole merge mechanism. If
a split can restore the absorbed entity's facts *because nothing is deleted*,
then a merge must never re-point those facts in the first place: a merge is an
**assertion** that two ids name one company, and it is resolved when the corpus
is read, not when the merge is decided. That is why there is no `UPDATE fact SET
subject_id = ...` anywhere in `margin.er`.

What that leaves missing from 0002's schema is a way to say *this merge no
longer applies*:

1. **`entity_merge.reversed_at`.** Without it, the only way to undo a merge is
   `DELETE FROM entity_merge`, which destroys the record that the merge ever
   happened — and the record is the point. §7.5 wants human decisions kept as
   "labelled training data for re-weighting the scorer"; a merge that was made
   and then reversed is the single most informative label there is, because it
   is a scored pair the scorer got *wrong*. Deleting it throws away the only
   examples worth learning from.

2. **`one_live_absorber`.** A partial unique index on `absorbed_id` where
   `reversed_at IS NULL`. An entity absorbed by two different survivors at once
   is not a merge, it is a contradiction, and `entity_canonical` below would
   return two canonical ids for one entity and silently double every count
   taken through it. Partial rather than total so that an entity split off and
   later merged elsewhere is still allowed — which is exactly the sequence a
   review queue produces when a reviewer corrects a mistake.

3. **`ix_entity_merge_surviving`.** Read-time resolution walks from survivor to
   absorbed on every query that goes through the view; the primary key is
   `(surviving_id, absorbed_id)` so this is nearly redundant, but it covers the
   `reversed_at IS NULL` filter without the heap.

4. **`entity_canonical`.** A view, not a table: one row per entity giving the id
   that now speaks for it. A recursive CTE so a chain (C absorbed into B, B
   into A) collapses to A in one hop rather than however many the merge history
   happens to be deep. It is a view because §7.12's forensics are hand-written
   SQL, and "which company is this really" should not require a reader to know
   the merge table's recursion.

   `margin.er` additionally refuses any merge whose two sides already resolve to
   the same canonical id, which is what keeps the forest a forest: the unique
   index above forbids two parents, and that check forbids a cycle.

Forward-only (§11.13); `downgrade()` raises.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


#: One row per entity: the id that now speaks for it. An entity that was never
#: absorbed maps to itself, so a join against this view is always safe and
#: never loses rows — which matters because every count in the M1 exit test
#: goes through it.
ENTITY_CANONICAL = """
CREATE VIEW entity_canonical AS
WITH RECURSIVE chain (entity_id, canonical_id, depth) AS (
    -- Roots: every entity that no live merge has absorbed.
    SELECT e.entity_id, e.entity_id, 0
      FROM entity e
     WHERE NOT EXISTS (
               SELECT 1 FROM entity_merge m
                WHERE m.absorbed_id = e.entity_id
                  AND m.reversed_at IS NULL
           )
    UNION ALL
    -- Walk down each live merge, carrying the root's id with us.
    SELECT m.absorbed_id, c.canonical_id, c.depth + 1
      FROM entity_merge m
      JOIN chain c ON c.entity_id = m.surviving_id
     WHERE m.reversed_at IS NULL
       -- Belt and braces. `one_live_absorber` plus er.merge()'s same-root
       -- refusal make a cycle unreachable; this makes an unreachable bug a
       -- truncated answer instead of a server that never replies.
       AND c.depth < 32
)
SELECT entity_id, canonical_id FROM chain
"""


def upgrade() -> None:
    op.add_column(
        "entity_merge",
        sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "one_live_absorber",
        "entity_merge",
        ["absorbed_id"],
        unique=True,
        postgresql_where=sa.text("reversed_at IS NULL"),
    )
    op.create_index(
        "ix_entity_merge_surviving",
        "entity_merge",
        ["surviving_id"],
        postgresql_where=sa.text("reversed_at IS NULL"),
    )
    # A reversal must name its author, for the same reason a human ER decision
    # must: an unattributed undo is indistinguishable from a bug.
    op.add_column("entity_merge", sa.Column("reversed_by", sa.Text(), nullable=True))
    op.create_check_constraint(
        "reversal_is_attributed",
        "entity_merge",
        "(reversed_at IS NULL) = (reversed_by IS NULL)",
    )
    op.execute(ENTITY_CANONICAL)


def downgrade() -> None:
    raise RuntimeError(
        "Migrations are forward-only (BLUEPRINT.md §11.13). "
        "Restore from a backup (§9.9) and roll forward."
    )
