"""§9.6's right to erasure, and the tombstone that makes it hold.

> | Right to erasure | `DELETE /person/{id}` cascades to facts, drafts and
> embeddings, and writes a tombstone so re-ingestion cannot resurrect the
> record |
>
> **The tombstone detail matters.** Without it, erasure is undone by the next
> ingestion run, which would be a compliance failure that looks like a bug.

This is the one route in the system whose caller has no account, never asked
for anything, and has the strongest claim of anybody against it (§11.10). Five
decisions, each of which could have gone the other way.

## 1. The cascade is written out, because three foreign keys do not cascade

`person_id` cascades from `person` on six tables and `subject_id` cascades from
`entity` on three more, so "delete the person row" is *almost* the whole
erasure. Three references are `NO ACTION`, and a plain `DELETE FROM person`
therefore **raises** rather than erasing:

| Reference | Why it blocks | What this does |
|---|---|---|
| `outbox.draft_id → draft` | the draft cascades from the person; the outbox row referencing it does not | deletes the outbox rows first |
| `outreach_event.person_id` | an event about a relationship with this person | deletes them |
| `draft_binding.fact_id → fact` | a sentence bound to a fact about this person | deletes those bindings |
| `er_decision.left_id/right_id` | §9.7 keeps `er_decision` **permanently** — "it is the training set" | deletes the rows naming this entity, and §4 below argues it |
| `entity_merge.absorbed_id/surviving_id` | the reversible-merge record (migration 0003) | deletes the rows naming this entity |

Writing them out is also the only way the erasure can *count* what it removed,
and the counts are the only evidence left once the rows are gone.

## 2. The send record goes, and the audit record stays

§11.11 settles the shape of this for the user's own deletion and the same
argument applies to a recipient's: `audit_log` survives, because it is the
evidence that an erasure was honoured, and it is not a second copy of what was
erased. It needs no redaction here — every subject this system writes is one
of *our* identifiers (`outbox:<uuid>`, `draft:<uuid>`) or a hash prefix
(`deliver.guard`'s `send_blocked`), never an address and never a name. So the
log keeps saying "a letter was sent, and later somebody's record was erased",
which is exactly what it is for.

The `outbox` row itself does **not** survive, and that is the harder call. It
holds `recipient` in clear and `payload` with the rendered letter in it — a
letter *about* the erased person, addressed to them. Keeping it, even
redacted, would mean the one table that must not hold personal data after an
erasure is the one holding the most of it, and "redacted" is a promise about
every future column added to that table. The record of the act is in
`audit_log`; the copy of the letter is not a record, it is the data.

## 3. Suppression is written, not deleted

`suppression` is permanent (§9.7) and global (§11.1). An erasure therefore
*adds* to it: one row per known address, `reason = 'erasure'`, which migration
0001's CHECK has carried since before anything could write it.

This looks like a contradiction — erasing somebody by storing a hash of their
address — and it is the right reading of both duties. `address_sha256` is a
hash, not an address: it cannot be written to, sold, or read back, and it
exists so that `assert_sendable` refuses a letter this product would otherwise
be free to re-derive from a mail pattern tomorrow. §11.11 makes the same trade
for a departing user's own suppressions and for the same reason: *a person who
said stop must not become contactable again.*

## 4. `er_decision` loses rows, and §9.7 says it is permanent

Both statements are in the document and they conflict for exactly one kind of
row: an ER pair naming an erased person's entity. The conflict is resolved in
favour of erasure, because one side is a statutory obligation to a person and
the other is a training set for a classifier that does not exist yet (§7.13:
"nothing is trained; four small components are fitted"). An erasure that spared
a table because its contents were useful would be an erasure in name.

In practice the set is empty: person-level ER is **G7, open**, so no
`er_decision` row has ever named a person entity. The code deletes them
anyway and counts what it deleted, because "this cannot happen" is how a
cascade acquires a 500 three milestones later.

## 5. What the tombstone cannot do, stated here as well as in the migration

The guard is exact on `sha256(company_id || person_key(name))`, because that is
the identity `corpus.find_person_at_company` resolves on. Until P3.5 both were
`lower(name)`, so "Aditi Rao." re-landed an erased "Aditi Rao"; now the writer
and the guard fold the same respellings — accents, case, punctuation, spacing,
leading titles — and no more. Tombstones written before that hold the old key
and cannot be rewritten (they are hashes), so `is_tombstoned` reads both.

What it still cannot do: refuse the same founder **at another company**, or
under an initial or a transliteration. Those need person matching that is
fuzzy, inside a privacy guarantee, where a false positive refuses — or, in the
merge direction, erases — somebody else. The suppression row keyed on the
**address** hash is what bounds that remainder: a re-landed person reached at
an erased address is still unsendable.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import normalize

log = logging.getLogger("margin.ops.erase")

#: `suppression.reason`'s value for this path. Migration 0001's CHECK.
REASON_ERASURE: Final = "erasure"

#: Migration 0011's `ck_person_tombstone_requested_via`.
VIA_CAPABILITY: Final = "capability"
VIA_OPERATOR: Final = "operator"
VIA_DRILL: Final = "drill"
CHANNELS: Final[tuple[str, ...]] = (VIA_CAPABILITY, VIA_OPERATOR, VIA_DRILL)

#: Unit separator between the two halves of the identity, so that a company id
#: ending in a digit and a name beginning with one cannot produce the same
#: hash as a different pair. A delimiter that cannot appear in either half is
#: the whole reason this is not a bare concatenation.
_SEP: Final = "\x1f"


def identity_hash(company_id: str, name: str) -> str:
    """The tombstone key: `sha256(company_id || 0x1f || person_key(name))`.

    Must match `corpus.find_person_at_company`'s resolution exactly, because a
    guard that normalises differently from the writer it guards is not a
    guard: narrower, and a respelling lands past it (P3.5, the bug this fixed);
    wider, and it refuses a person the writer would have kept apart. So
    `normalize.person_key` and nothing else — not `norm_name`, which is for
    companies.
    """
    message = f"{str(company_id).strip()}{_SEP}{normalize.person_key(name)}"
    return hashlib.sha256(message.encode()).hexdigest()


def legacy_identity_hash(company_id: str, name: str) -> str:
    """The key tombstones were written with before P3.5: `lower(name)`.

    Read, never written. A tombstone is a hash, so the ones already on disk
    cannot be re-keyed, and dropping this would quietly un-erase everybody
    whose name has a full stop, an accent or a double space in it.
    """
    message = f"{str(company_id).strip()}{_SEP}{(name or '').strip().lower()}"
    return hashlib.sha256(message.encode()).hexdigest()


@dataclasses.dataclass(frozen=True, slots=True)
class Erased:
    """What one erasure did. No name, no address, no company."""

    found: bool
    tombstone_id: str | None
    already_erased: bool
    removed: dict[str, int]
    addresses_suppressed: int
    identities: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "erased": self.found,
            "tombstone_id": self.tombstone_id,
            "already_erased": self.already_erased,
            "removed": self.removed,
            "addresses_suppressed": self.addresses_suppressed,
            "tombstones_written": self.identities,
        }


_COUNTS: Final[tuple[tuple[str, str], ...]] = (
    ("fact", "SELECT count(*) FROM fact WHERE subject_id = CAST(:e AS uuid)"),
    ("affiliation", "SELECT count(*) FROM affiliation WHERE person_id = CAST(:p AS uuid)"),
    (
        "email_candidate",
        "SELECT count(*) FROM email_candidate WHERE person_id = CAST(:p AS uuid)",
    ),
    ("draft", "SELECT count(*) FROM draft WHERE person_id = CAST(:p AS uuid)"),
    (
        "candidate_score",
        "SELECT count(*) FROM candidate_score WHERE person_id = CAST(:p AS uuid)",
    ),
    ("thread", "SELECT count(*) FROM thread WHERE person_id = CAST(:p AS uuid)"),
    (
        "message",
        "SELECT count(*) FROM message m JOIN thread t ON t.thread_id = m.thread_id "
        " WHERE t.person_id = CAST(:p AS uuid)",
    ),
    (
        "outbox",
        "SELECT count(*) FROM outbox o JOIN draft d ON d.draft_id = o.draft_id "
        " WHERE d.person_id = CAST(:p AS uuid)",
    ),
    (
        "outreach_event",
        "SELECT count(*) FROM outreach_event WHERE person_id = CAST(:p AS uuid)",
    ),
    ("entity_block", "SELECT count(*) FROM entity_block WHERE entity_id = CAST(:e AS uuid)"),
)


def preview(session: Session, person_id: str) -> dict[str, int] | None:
    """What an erasure would remove. `None` when the person does not exist.

    Exists for the drill and for the tests, not for the route: an unauthenticated
    caller must not be able to ask how much data this system holds about a
    person, which is what a public dry-run endpoint would be.
    """
    row = session.execute(
        text("SELECT entity_id FROM person WHERE person_id = CAST(:p AS uuid)"),
        {"p": person_id},
    ).first()
    if row is None:
        return None
    return {
        name: int(session.execute(text(sql), {"p": person_id, "e": str(row.entity_id)}).scalar() or 0)
        for name, sql in _COUNTS
    }


def erase(
    session: Session,
    person_id: str,
    *,
    requested_via: str,
    trace_id: str | None = None,
    actor: str | None = None,
) -> Erased:
    """Honour one erasure request. Idempotent, and it never says who it was.

    The caller commits. Everything here is one transaction on purpose: a
    cascade that committed halfway would leave a person whose facts are gone
    and whose drafts are not, which is neither erased nor intact.

    `actor` is what lands in §9.5's `audit_log.actor`, and it exists because
    `requested_via` is not enough. The channel says *how* the request arrived
    — a letter's token, an operator, the drill — and for the operator channel
    that collapsed two different events into one: an erasure performed by a
    named admin and one performed by whoever holds the scheduler's shared
    secret both recorded `recipient:operator`. Distinguishing them is the
    whole reason `ops.routes.Authority` exists, and until this argument did
    too, the authority reached the application log and not the audit row —
    which is the one that survives, and the only one a regulator reads.

    Defaults to `recipient:<channel>`, so a caller with no authority to name
    (the drill, a direct call in a test) records exactly what it did before.
    """
    if requested_via not in CHANNELS:  # pragma: no cover - guard
        raise ValueError(f"unknown erasure channel {requested_via!r}")

    person = session.execute(
        text(
            """
            SELECT p.person_id, p.entity_id, p.name
              FROM person p WHERE p.person_id = CAST(:p AS uuid)
            """
        ),
        {"p": person_id},
    ).first()
    if person is None:
        # An unknown id and an already-erased one look the same from outside,
        # for the reason `consent.unsubscribe` gives about spent tokens: a
        # route a stranger can call must not become an oracle for which people
        # this corpus holds.
        return Erased(False, None, False, {}, 0, 0)

    entity_id = str(person.entity_id)
    removed = {
        name: int(
            session.execute(text(sql), {"p": person_id, "e": entity_id}).scalar() or 0
        )
        for name, sql in _COUNTS
    }

    # ── the identities this person resolves under ───────────────────────
    # One per affiliation: a person affiliated to two companies is landed
    # under two identities by `_land_person`, and a tombstone for one of them
    # would let the next ingest re-create them through the other.
    companies = [
        str(r.company_id)
        for r in session.execute(
            text("SELECT company_id FROM affiliation WHERE person_id = CAST(:p AS uuid)"),
            {"p": person_id},
        ).all()
    ]
    identities = [identity_hash(cid, person.name) for cid in companies]

    # ── addresses, suppressed before anything is deleted ────────────────
    # Read from `email_candidate` while it still exists. The order matters:
    # after the cascade there is nothing left to learn the hashes from, and a
    # suppression written second would be a suppression that a crash loses
    # while the deletion stands.
    address_hashes = [
        r.address_sha256
        for r in session.execute(
            text(
                "SELECT DISTINCT address_sha256 FROM email_candidate "
                " WHERE person_id = CAST(:p AS uuid) AND address_sha256 IS NOT NULL"
            ),
            {"p": person_id},
        ).all()
    ]
    suppressed = 0
    for digest in address_hashes:
        inserted = session.execute(
            text(
                """
                INSERT INTO suppression (address_sha256, reason)
                VALUES (:h, :reason)
                ON CONFLICT (address_sha256) WHERE address_sha256 IS NOT NULL
                DO NOTHING
                RETURNING suppression_id
                """
            ),
            {"h": digest, "reason": REASON_ERASURE},
        ).first()
        if inserted is not None:
            suppressed += 1

    # ── the five references that do not cascade, in dependency order ────
    session.execute(
        text(
            """
            DELETE FROM draft_binding
             WHERE fact_id IN (SELECT fact_id FROM fact WHERE subject_id = CAST(:e AS uuid))
            """
        ),
        {"e": entity_id},
    )
    session.execute(
        text(
            """
            DELETE FROM outbox
             WHERE draft_id IN (SELECT draft_id FROM draft WHERE person_id = CAST(:p AS uuid))
            """
        ),
        {"p": person_id},
    )
    session.execute(
        text("DELETE FROM outreach_event WHERE person_id = CAST(:p AS uuid)"),
        {"p": person_id},
    )
    for table, columns in (
        ("er_decision", ("left_id", "right_id")),
        ("entity_merge", ("absorbed_id", "surviving_id")),
    ):
        where = " OR ".join(f"{c} = CAST(:e AS uuid)" for c in columns)
        removed[table] = int(
            session.execute(
                text(f"SELECT count(*) FROM {table} WHERE {where}"), {"e": entity_id}  # noqa: S608 - interpolates module constants only; values are bound
            ).scalar()
            or 0
        )
        session.execute(text(f"DELETE FROM {table} WHERE {where}"), {"e": entity_id})  # noqa: S608 - interpolates module constants only; values are bound

    # ── and then the one delete that does the rest ──────────────────────
    # `entity`, not `person`: the entity is what `fact.subject_id` and
    # `entity_block.entity_id` hang off, and deleting the person row would
    # leave both behind — the facts being precisely what §9.6 says must go.
    session.execute(text("DELETE FROM entity WHERE entity_id = CAST(:e AS uuid)"), {"e": entity_id})
    removed["person"] = 1
    removed["entity"] = 1

    # ── the tombstone ───────────────────────────────────────────────────
    first_id: str | None = None
    already = True
    for digest in identities or [identity_hash("", person.name)]:
        row = session.execute(
            text(
                """
                INSERT INTO person_tombstone (identity_sha256, requested_via, removed)
                VALUES (:h, :via, CAST(:removed AS jsonb))
                ON CONFLICT (identity_sha256) DO NOTHING
                RETURNING tombstone_id
                """
            ),
            {"h": digest, "via": requested_via, "removed": json.dumps(removed)},
        ).first()
        if row is not None:
            already = False
            first_id = first_id or str(row.tombstone_id)
    if first_id is None:
        first_id = str(
            session.execute(
                text(
                    "SELECT tombstone_id FROM person_tombstone "
                    " WHERE identity_sha256 = :h"
                ),
                {"h": identities[0] if identities else identity_hash("", person.name)},
            ).scalar()
        )

    # §9.10: the evidence the request was honoured. The subject is the
    # tombstone, which is a hash and a count — not the person.
    session.execute(
        text(
            """
            INSERT INTO audit_log (user_id, actor, action, subject, trace_id)
            VALUES (NULL, :actor, 'erasure', :subject, :trace)
            """
        ),
        {
            "actor": actor or f"recipient:{requested_via}",
            "subject": f"tombstone:{first_id}",
            "trace": trace_id,
        },
    )
    log.warning(
        "erasure honoured",
        extra={
            "tombstones": len(identities),
            "tables": sum(1 for v in removed.values() if v),
            "via": requested_via,
        },
    )
    return Erased(
        found=True,
        tombstone_id=first_id,
        already_erased=already,
        removed=removed,
        addresses_suppressed=suppressed,
        identities=len(identities),
    )


def is_tombstoned(session: Session, company_id: str, name: str) -> bool:
    """Would landing this person undo an erasure? One index lookup.

    Called by `corpus._land_person` and `replies.referral.chain` — the two
    writers of the `person` table (`corpus`'s docstring: "the only thing that
    writes `entity`, `company`, `person`, `affiliation`"), and both are reached
    without a human in the loop.
    """
    keys = sorted({identity_hash(company_id, name), legacy_identity_hash(company_id, name)})
    return (
        session.execute(
            text("SELECT 1 FROM person_tombstone WHERE identity_sha256 = ANY(:h)"),
            {"h": keys},
        ).first()
        is not None
    )


def count(session: Session) -> int:
    """How many erasures this deployment has honoured. §9.3 has six numbers
    and this is not one of them — it belongs in the drill's report and in the
    data-processing note's "we have honoured N requests", not on the
    dashboard."""
    return int(session.execute(text("SELECT count(*) FROM person_tombstone")).scalar() or 0)


def person_for_token(session: Session, token: str) -> str | None:
    """The person a letter was addressed to, from that letter's own token.

    §11.10's fourth document promises a route "reachable without an account".
    A bare `DELETE /person/{id}` would be that and also a corpus-deletion
    endpoint for anybody who can guess a uuid (`routes.py` §2), so the
    recipient's authority comes from the thing they already hold: the
    unsubscribe token in the letter this system sent them. Holding a letter
    addressed to you authorises erasing **you**, because the token resolves to
    the person its own draft names — and `consent.mint_token` derives that
    token under `MAILBOX_KEY`, so it cannot be computed for somebody else.

    `None` for an unknown token, which the route must not distinguish from an
    unknown person for the reason `erase` gives about oracles.
    """
    row = session.execute(
        text(
            """
            SELECT d.person_id
              FROM outbox o JOIN draft d ON d.draft_id = o.draft_id
             WHERE o.unsubscribe_token = :t
            """
        ),
        {"t": (token or "").strip()},
    ).first()
    return None if row is None else str(row.person_id)
