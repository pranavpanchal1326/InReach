"""M2 — `has_github_org`, the org a company published rather than one we guessed.

`discover.github_org_guesses` builds logins from the domain label and
`collect_github` makes each admissible by checking that the org's `blog` field
points back at the domain. That corroboration is sound and it is also where
the route loses most of its yield: measured over the cohort, the `blog` check
admits about 2 orgs in 15, because an org's website field is usually empty or
points at a docs site.

YC prints the company's GitHub URL on its own company page, and **measured, a
quarter of the cohort's pages carry one**. A login the company gave its
investor is not a guess, so it needs no corroboration — it needs a predicate,
so that the cohort pass can land it once and every later run can read it back
instead of re-deriving it.

`highest_tier` with `company_site` first: whoever published the link is the
company or its investor, and neither an aggregator nor a registry is in a
position to know a company's GitHub org better than the company is.
Single-valued: a company has one primary org, and two live values is a
resolution problem rather than a company with two.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.bulk_insert(
        sa.table(
            "survivorship_rule",
            sa.column("predicate", sa.Text()),
            sa.column("strategy", sa.Text()),
            sa.column("tier_order", postgresql.ARRAY(sa.Text())),
        ),
        [
            {
                "predicate": "has_github_org",
                "strategy": "highest_tier",
                "tier_order": ["company_site", "aggregator", "registry", "press"],
            }
        ],
    )


def downgrade() -> None:
    raise RuntimeError(
        "Migrations are forward-only (BLUEPRINT.md §11.13). "
        "Restore from a backup (§9.9) and roll forward."
    )
