"""M3 — the two surfaces retrieval reads, and the one it writes.

§7.6 specifies stage 1a over a `tsvector` and stage 1b over a `halfvec`.
Migration 0001 created both columns and nothing filled either of them, which is
the state M3 starts from: a GIN index over a column that is always `NULL` and an
HNSW index over a column that is always `NULL`.

Two of the three changes here exist because a *derived* column that application
code maintains is a column that will eventually disagree with the row it is
derived from.

**1. `company.search` becomes `GENERATED ALWAYS AS … STORED`.**

§7.6 writes it that way and this repository had it as a plain column. The
difference is not stylistic. `corpus._ENRICH_COMPANY` fills gaps on a company
every time a later source knows something the first one did not — so
`description` and `tech_csv` change *after* the row is written, by a statement
that has no reason to know a search column exists. A trigger would work; a
generated column cannot be forgotten, cannot be skipped by a batch `UPDATE`, and
cannot be got wrong by the one path that writes 150,000 rows with raw SQL. The
expression is §7.6's, verbatim, including the two decisions that section argues
for: `simple` (unstemmed) for `name` and `tech_csv`, so `Razorpay` stays
`Razorpay`, and the `A`/`B`/`C` weights.

**2. `company.embed_digest` is generated too, and it is what makes
re-embedding cheap.**

A vector is stale when the text it was built from has changed, and the only
honest way to know that is to compare the text. `embed_digest` is the md5 of the
document text as it is *now*; `embedded_digest` is a plain column holding the
digest of the text the stored vector was *actually* built from. A company needs
embedding exactly when

    embedding IS NULL OR embedded_digest IS DISTINCT FROM embed_digest

which is a predicate Postgres can answer from a partial index, so the nightly
sweep costs O(stale) rather than O(corpus). Without the pair, the alternatives
are re-embedding everything (150,000 model calls a night) or re-embedding
nothing and quietly serving vectors for text that has since changed.

`company_doc_text()` is an `IMMUTABLE` function and is the single definition of
*what text represents a company*. The generated column calls it and so does the
embed handler's `SELECT`, which means the digest cannot describe a different
string from the one that was encoded. That is the whole reason it is a function
in the database rather than an f-string in Python.

**3. `embed_model` and `embedded_at` are provenance, not bookkeeping.**

§7.6's measured comparison is between two models whose vectors are not
comparable with each other. A corpus half-embedded by `all-MiniLM-L6-v2` and
half by `bge-small-en-v1.5` returns a ranking that means nothing, and nothing in
the vector itself says which model produced it. The column says. Swapping models
is then an operator action — `tools/m3.py reembed --model-changed`, which clears
`embedded_digest` and lets the sweep do the rest — rather than a silent
corruption of the index.

Forward-only (§11.13); `downgrade()` raises.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


#: §7.6's generated expression, verbatim apart from the column names this
#: schema uses. Kept as a constant so the model's `server_default`-equivalent
#: comment and this migration cannot drift apart in review.
SEARCH_EXPRESSION = """
   setweight(to_tsvector('simple',  coalesce(name, '')),        'A')
|| setweight(to_tsvector('english', coalesce(description, '')), 'B')
|| setweight(to_tsvector('simple',  coalesce(tech_csv, '')),    'A')
|| setweight(to_tsvector('english', coalesce(recent_text, '')), 'C')
"""

#: What text represents a company, in one place. Order matters a little and
#: emptiness matters more: a `NULL` column must contribute nothing rather than a
#: blank line, because a blank line changes the digest and would re-embed every
#: company whose description arrived later as `NULL`.
DOC_TEXT_FUNCTION = """
CREATE OR REPLACE FUNCTION company_doc_text(
    name text, sector text, tech_csv text, description text, recent_text text
) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT array_to_string(
           array_remove(
             ARRAY[
               nullif(btrim(coalesce(name, '')), ''),
               nullif(btrim(coalesce(sector, '')), ''),
               nullif(btrim(coalesce(tech_csv, '')), ''),
               nullif(btrim(coalesce(description, '')), ''),
               nullif(btrim(coalesce(recent_text, '')), '')
             ], NULL),
           E'\\n')
$$
"""

DOC_TEXT_COMMENT = """
COMMENT ON FUNCTION company_doc_text(text, text, text, text, text) IS
  'The document a company is embedded as (BLUEPRINT.md 7.6). Called by both '
  'company.embed_digest and margin.retrieval.embed, so the digest always '
  'describes the exact string that was encoded.'
"""


def upgrade() -> None:
    op.execute(DOC_TEXT_FUNCTION)
    op.execute(DOC_TEXT_COMMENT)

    # ── 1. `search`, regenerated rather than maintained ─────────────────
    #
    # Dropped and re-added because Postgres cannot convert a plain column into
    # a generated one. Safe for exactly one reason: nothing has ever written to
    # it, so there is no data to lose — and from here nothing *can* write to it,
    # which is the point. The index goes with the column and comes back after.
    op.drop_index("ix_company_search", table_name="company")
    op.drop_column("company", "search")
    op.execute(
        f"ALTER TABLE company ADD COLUMN search tsvector "
        f"GENERATED ALWAYS AS ({SEARCH_EXPRESSION}) STORED"
    )
    op.create_index("ix_company_search", "company", ["search"], postgresql_using="gin")

    # ── 2. the digest pair ──────────────────────────────────────────────
    op.execute(
        "ALTER TABLE company ADD COLUMN embed_digest bytea "
        "GENERATED ALWAYS AS (decode(md5(company_doc_text("
        "  name, sector::text, tech_csv, description, recent_text)), 'hex')) STORED"
    )
    op.add_column("company", sa.Column("embedded_digest", sa.LargeBinary(), nullable=True))
    op.add_column("company", sa.Column("embed_model", sa.Text(), nullable=True))
    op.add_column(
        "company",
        sa.Column("embedded_at", sa.DateTime(timezone=True), nullable=True),
    )

    # A vector and the digest of the text it was built from are present
    # together or not at all. Without this, a half-written row reads as "fresh"
    # — the digest matches and the vector is `NULL` — and the sweep skips it
    # forever.
    op.create_check_constraint(
        "embedded_digest_paired",
        "company",
        "(embedding IS NULL) = (embedded_digest IS NULL)",
    )

    # ── 3. the stale queue, as an index ─────────────────────────────────
    #
    # Partial on the predicate the sweep asks for, so a corpus where nothing
    # has changed costs one index scan returning nothing rather than a
    # sequential scan over 150,000 rows every night (§9.2's budget is storage,
    # but the tick's budget is time).
    op.execute(
        """
        CREATE INDEX ix_company_embed_stale ON company (company_id)
         WHERE embedding IS NULL
            OR embedded_digest IS DISTINCT FROM embed_digest
        """
    )


def downgrade() -> None:
    raise RuntimeError(
        "Migrations are forward-only (BLUEPRINT.md §11.13). "
        "Restore from a backup (§9.9) and roll forward."
    )
