"""YC's tags are categories, not a stack — retract what yc-v1 filed as one.

`margin.ingest.sources.yc` at `yc-v1` wrote each company's YC tags ("SaaS",
"B2B", "Fintech", "AI") as a `uses_technology` fact and into
`company.tech_csv`. `rank.capability_fit` reads both as the company's stated
need and intersects them with a résumé's skills, so "B2B" met "python" and
every candidate in a seeded database scored a fit of zero: measured, 234 of
234 rows.

`yc-v2` files the same tags as `operates_in`. This migration retires the
`yc-v1` rows so a database that already holds them reads the same as one
built today:

- each live `uses_technology` fact whose extractor is `yc-v1` is retracted,
  the one `UPDATE` the ledger allows (`facts.retract`); the row stays, so a
  letter that cited one still resolves its citation;
- `company.tech_csv` is cleared where those facts are its source. Migration
  0006's generated `embed_digest` moves with it, so the hourly embed sweep
  re-embeds those companies without being asked.

The tags themselves are not re-written as `operates_in` here. A fact's id is a
hash over its source URL, which only the adapter knows how to state, and the
categories are already carried by yc-v1's `operates_in` industries claim.

Data only: the schema of record (Appendix B) is unchanged.
"""

from __future__ import annotations

from alembic import op

revision: str = "0014"
down_revision: str = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE company c
           SET tech_csv = NULL
         WHERE c.tech_csv IS NOT NULL
           AND EXISTS (SELECT 1 FROM fact f
                        WHERE f.subject_id = c.entity_id
                          AND f.predicate = 'uses_technology'
                          AND f.extractor = 'yc-v1')
        """
    )
    op.execute(
        """
        UPDATE fact
           SET retracted_at = now()
         WHERE predicate = 'uses_technology'
           AND extractor = 'yc-v1'
           AND retracted_at IS NULL
        """
    )


def downgrade() -> None:
    raise RuntimeError(
        "Migrations are forward-only (BLUEPRINT.md §11.13). "
        "Restore from a backup (§9.9) and roll forward."
    )
