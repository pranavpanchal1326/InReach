"""§11.10's four documents, published.

> A product that sends mail in a person's name on their behalf needs four
> documents… The fourth is the one most products skip and the one this product
> most needs. The people with the strongest claim against this system never
> signed up for it, so the route by which they exercise their rights has to be
> public, has to be reachable without an account, and has to be honoured within
> the statutory window. `DELETE /person/{id}` with a tombstone already exists
> (§9.6); **what was missing is a page that tells a founder it exists.**

Appendix F **G24**: *"The legal documents do not exist. §11.10 names four. None
is written. This blocks any real user, and nothing else blocks on it."* This
module is what makes four files into a published surface, and it is three
decisions wide.

**1. One copy, in `docs/legal/`.** The documents are Markdown in the docs tree,
not strings in Python and not rows in a table. §11.13's rule about a second
source of truth is the reason: a privacy notice that exists twice is a privacy
notice that will eventually disagree with itself about a retention window, and
the version history of these four files is the only change log a free-tier
product can honestly claim to keep.

**2. The manifest is in code, and a missing file is an error.** `DOCUMENTS` has
exactly four entries. `GET /legal` reports a missing one as missing rather than
returning a shorter list — a legal surface that silently has three documents is
the failure G24 describes, arrived at from the other direction.

**3. Each document carries one assertable claim.** §11.10's table says what
each document "must say", and `required` is a phrase from that clause which the
file has to contain. `tests/test_m10_legal.py` checks all four. That is a weak
test of a legal document and a strong test of the thing that actually goes
wrong: a file that was created to satisfy a checklist and says nothing about
the clause it was created for.
"""

from __future__ import annotations

import dataclasses
import hashlib
from pathlib import Path
from typing import Any, Final

from margin.config import settings


@dataclasses.dataclass(frozen=True, slots=True)
class Document:
    """One of §11.10's four."""

    slug: str
    title: str
    #: §11.10's "the one thing it must say", as the table states it.
    must_say: str
    #: A phrase the file must contain for `must_say` to be more than a label.
    required: str
    filename: str


DOCUMENTS: Final[tuple[Document, ...]] = (
    Document(
        "terms",
        "Terms of use",
        "what the user is responsible for — it is their name on the letter",
        "It is your name on the letter",
        "terms.md",
    ),
    Document(
        "privacy",
        "Privacy policy",
        "DPDP notice: what is collected, why, retention, the erasure route",
        "Digital Personal Data Protection Act, 2023",
        "privacy.md",
    ),
    Document(
        "acceptable-use",
        "Acceptable use",
        "no bulk unsolicited commercial mail, no scraping on our behalf, "
        "no impersonation; breach ends the account",
        "a breach ends the account",
        "acceptable-use.md",
    ),
    Document(
        "data-processing",
        "If you received a letter sent through this product",
        "what we hold about recipients, and how a recipient exercises erasure "
        "without having an account",
        "without an account",
        "data-processing.md",
    ),
)

BY_SLUG: Final[dict[str, Document]] = {d.slug: d for d in DOCUMENTS}


def directory() -> Path:
    """Where the documents live.

    `MARGIN_LEGAL_DIR` first, because the deployment that serves these may not
    be a git checkout — the repository has no container build (§10.3 ships on a
    free Space from source), so the default is the checkout's own `docs/legal`
    and the override is what a different layout needs. No search path and no
    guessing: one setting, one default, and `available()` says which it found.
    """
    configured = settings().legal_dir.strip()
    if configured:
        return Path(configured).expanduser()
    # margin/ops/legal.py → margin/ops → margin → api → repo root
    return Path(__file__).resolve().parents[3] / "docs" / "legal"


def path_for(slug: str) -> Path | None:
    doc = BY_SLUG.get(slug)
    return None if doc is None else directory() / doc.filename


def read(slug: str) -> str | None:
    """The document's Markdown, or `None` if this deployment has no copy."""
    path = path_for(slug)
    if path is None or not path.is_file():
        return None
    return path.read_text(encoding="utf-8")


def index() -> dict[str, Any]:
    """§11.10's table, with what this deployment can actually serve.

    `complete` is the claim G24 is about, and it is computed from the
    filesystem rather than asserted. A deployment missing a document reports
    `published: false` on that row and `complete: false` at the top — which is
    what `tools/m10.py legal` and `/health`'s operator read both check.
    """
    rows = []
    for doc in DOCUMENTS:
        body = read(doc.slug)
        rows.append(
            {
                "slug": doc.slug,
                "title": doc.title,
                "must_say": doc.must_say,
                "published": body is not None,
                # A content hash, so that "the document changed" is answerable
                # without keeping a copy of every version here. The audit
                # trail is git; this is how an operator spots a divergence
                # between what is deployed and what was reviewed.
                "sha256": hashlib.sha256(body.encode()).hexdigest() if body else None,
                "bytes": len(body.encode()) if body else 0,
                "url": f"/legal/{doc.slug}",
            }
        )
    return {
        "documents": rows,
        "count": len(rows),
        "complete": all(r["published"] for r in rows),
        "source": str(directory()),
    }
