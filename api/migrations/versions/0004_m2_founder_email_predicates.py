"""M2 — the predicates the founder-email waterfall asserts.

Five predicates, and a `survivorship_rule` row for each. `margin.facts` rejects
a predicate that is not in its vocabulary, and §7.3 says a predicate with no
rule is a predicate nobody decided about — so the vocabulary and the rule table
move together, in one migration, or discovery writes facts nothing can resolve.

What M2 adds, and why each strategy is what it is:

* `public_email` — multi-valued. A founder's address published on their own
  GitHub profile and the address on their commits are two artefacts, not two
  claims in conflict, and `docs/21`'s whole method is corroboration across
  artefacts. `highest_tier` with `company_site` first: a page the person wrote
  outranks an aggregator that guessed.
* `registered_email` — multi-valued, `registry` first. The registrar is the
  author of what a company filed. The committed MCA sample is redacted to
  `email_domain`, so this predicate is live only for a keyed run; it exists now
  because `discover.mca_filed_addresses` reads it and a reader should be able
  to see from the schema that the route is wired, not guess.
* `github_login` — single-valued. Two live logins for one person means the
  resolver merged two people.
* `declares_role` — single-valued, `company_site` first. A claim about now; a
  newer profile supersedes an older one rather than contradicting it.
* `commits_to` — multi-valued, `most_recent`. Deliberately not `employs`: a
  commit in a company's repository evidences a contribution, and reading it as
  employment is exactly the inference the cohort caveat in `tools/m2.py` warns
  about.

`registered_email` carries no `person`-vs-`company` marker because nothing in
§7.3 does: the subject is an `entity_id` and the entity knows its own kind.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


SURVIVORSHIP: tuple[tuple[str, str, tuple[str, ...] | None], ...] = (
    ("public_email", "highest_tier", ("company_site", "registry", "aggregator", "press")),
    ("registered_email", "highest_tier", ("registry", "company_site", "aggregator")),
    ("github_login", "highest_tier", ("company_site", "aggregator", "registry", "press")),
    ("declares_role", "highest_tier", ("company_site", "aggregator", "press", "registry")),
    ("commits_to", "most_recent", None),
)


def upgrade() -> None:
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
