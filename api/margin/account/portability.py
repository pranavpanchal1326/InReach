"""§11.11 — leaving. Export is one file; deletion revokes on the way out.

> **Export.** `GET /export` returns one JSON file: profile, drafts, sent
> messages, replies, settings. DPDP portability, and also the thing that makes
> the product trustworthy to start using.
>
> **Deletion.** `DELETE /me` removes the user, their profile, drafts, outbox,
> threads, mailbox rows and settings, and revokes the OAuth grant at Google on
> the way out. What survives, deliberately: rows in `suppression` (a
> recipient's opt-out must outlive the account that triggered it) and
> `audit_log` entries, reduced to a hashed subject.

Three decisions worth stating, because each is a place where the obvious
implementation is wrong.

**Export reads through RLS, not around it.** Every query here runs inside
`as_user`, so the export of a user's data is built by the same policies that
serve their screens. The alternative — a privileged query with `WHERE user_id
= :u` — would be a second definition of "their data", and the two would
disagree the first time a table was added.

**Deletion is a `DELETE` on `app_user`, and the schema does the rest.**
Appendix B gives every per-user table `ON DELETE CASCADE` to `app_user`, which
is a stronger guarantee than a list of `DELETE` statements in this module:
a table added in M6 is covered by the cascade on the day it is created, and
would be missed by a hand-written list until somebody noticed. What this
module owns is the part the cascade cannot do — revoking at the provider
*first* (§11.3's order, for §11.11's reason), and leaving the two tables that
must survive.

**`audit_log` has no foreign key to `app_user`, deliberately** (`models.py`
says so), so the cascade does not touch it. The subject is reduced to a hash
here instead: the evidence that a deletion was honoured has to outlive the
account, and an audit row naming an address that was erased would be the same
personal data the erasure was for. Reduced, not removed — the row's `action`
and `at` are what make it evidence.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.account import auth, mailbox, rls

#: Each table, and the query that reads one user's rows from it. Written out
#: rather than reflected, because an export is a document somebody reads: the
#: column order, the joins and the omissions are editorial decisions, and a
#: `SELECT *` over a reflected table list would dump `token_nonce` into a file
#: the user downloads.
_EXPORT: dict[str, str] = {
    "profile": """
        SELECT profile_id, version, resume_ref, facts, preferences, voice,
               constraints, updated_at
          FROM profile ORDER BY version
    """,
    "settings": """
        SELECT send_days, send_window, daily_target, signature, never_mention,
               updated_at
          FROM user_setting
    """,
    "templates": "SELECT template_id, kind, body, is_default FROM template ORDER BY kind",
    # No token, encrypted or otherwise. `holds_grant` is the honest summary of
    # a column whose contents must not leave the database.
    "mailboxes": """
        SELECT mailbox_id, provider, address, display_name, scopes, status,
               daily_cap, warmup_day, refresh_token IS NOT NULL AS holds_grant
          FROM mailbox ORDER BY address
    """,
    "drafts": """
        SELECT draft_id, person_id, profile_id, state, model, created_at
          FROM draft ORDER BY created_at
    """,
    "draft_sentences": """
        SELECT draft_id, ordinal, text FROM draft_sentence
         ORDER BY draft_id, ordinal
    """,
    # The bindings are the product's whole claim about itself: every sentence
    # bound to a fact with a source. An export without them would be an export
    # of prose rather than of provenance (§11.8 depends on exactly these rows).
    "draft_bindings": """
        SELECT b.draft_id, b.ordinal, b.fact_id, b.span_start, b.span_end
          FROM draft_binding b ORDER BY b.draft_id, b.ordinal
    """,
    "gate_results": """
        SELECT draft_id, gate, outcome, score, threshold, duration_ms
          FROM gate_result ORDER BY draft_id, gate
    """,
    "sent": """
        SELECT outbox_id, mailbox_id, draft_id, recipient, state,
               provider_msg_id, rfc_message_id, thread_id, created_at
          FROM outbox ORDER BY created_at
    """,
    "threads": """
        SELECT thread_id, person_id, provider_thread_id, state, last_event_at
          FROM thread ORDER BY last_event_at
    """,
    "messages": """
        SELECT m.message_id, m.thread_id, m.direction, m.rfc_message_id,
               m.in_reply_to, m.body_text, m.classification, m.received_at
          FROM message m ORDER BY m.received_at
    """,
    "outreach_events": """
        SELECT event_id, draft_id, person_id, type, payload, occurred_at
          FROM outreach_event ORDER BY occurred_at
    """,
    "product_events": """
        SELECT event_id, name, payload, at FROM product_event ORDER BY at
    """,
    "candidate_scores": """
        SELECT person_id, profile_version, fit, warrant, receptivity, computed_at
          FROM candidate_score ORDER BY computed_at
    """,
}


def export(session: Session, principal: auth.Principal) -> dict[str, Any]:
    """One JSON-serialisable document: everything this product holds on them.

    Runs every query inside `as_user`, so what the file contains is exactly
    what the policies would serve — see the module docstring.
    """
    out: dict[str, Any] = {
        "exported_at": datetime.now(UTC).isoformat(),
        "format": "margin.export/1",
        "user": {
            "user_id": principal.user_id,
            "email": principal.email,
            "role": principal.role,
            "timezone": principal.timezone,
        },
        "note": (
            "Everything this product holds that is derived from you (§11.1). "
            "The shared corpus — companies, people, facts and their sources — "
            "is not yours and is not here; the fact ids in `draft_bindings` "
            "point into it."
        ),
    }
    with rls.as_user(session, principal.user_id, role=principal.role) as scoped:
        for name, query in _EXPORT.items():
            rows = scoped.execute(text(query)).all()
            out[name] = [_jsonable(dict(r._mapping)) for r in rows]
    return out


def _jsonable(row: dict[str, Any]) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    for key, value in row.items():
        if isinstance(value, datetime):
            clean[key] = value.isoformat()
        elif isinstance(value, (dict, list, str, int, float, bool)) or value is None:
            clean[key] = value
        else:
            # UUIDs, `Decimal`, `date`. `str` rather than a per-type branch:
            # this is a document for a person, not a wire protocol.
            clean[key] = str(value)
    return clean


def export_bytes(session: Session, principal: auth.Principal) -> bytes:
    return json.dumps(export(session, principal), indent=2).encode()


@dataclasses.dataclass(frozen=True, slots=True)
class Deleted:
    user_id: str
    mailboxes_revoked: int
    mailboxes_refused: int
    sessions_revoked: int
    suppression_rows_kept: int
    audit_rows_reduced: int
    #: `product_event` is `ON DELETE SET NULL` (migration 0001), so a user's
    #: funnel events outlive their account with no owner — §11.9's activation
    #: and retention metrics would otherwise be recomputed from a cohort that
    #: shrinks every time somebody leaves, which is a measurement that flatters
    #: itself. It is counted and returned for one reason: §11.11's claim is
    #: that what survives an erasure is *named in the privacy policy rather
    #: than discovered*, and a third survivor the response did not mention
    #: would make that claim false.
    product_events_anonymised: int


def delete_account(
    session: Session,
    principal: auth.Principal,
    *,
    exchange: mailbox.TokenExchange | None = None,
) -> Deleted:
    """§11.11's `DELETE /me`. Revokes at the provider first.

    A mailbox whose revoke the provider refuses does **not** stop the deletion.
    That is a judgement, and it goes the other way from §11.3's single-mailbox
    revoke on purpose: there, the user asked to disconnect one mailbox and can
    retry; here they have asked to leave, and refusing to delete their account
    because Google is returning 500s would hold a person's data hostage to a
    third party's availability. The refusal is counted, audited, and the grant
    is left for Google's own expiry — which is the honest outcome and is named
    in the response rather than hidden.
    """
    kept = int(session.execute(text("SELECT count(*) FROM suppression")).scalar_one())

    revoked = refused = 0
    rows = session.execute(
        text(
            "SELECT mailbox_id FROM mailbox WHERE user_id = CAST(:u AS uuid)"
        ),
        {"u": principal.user_id},
    ).all()
    for row in rows:
        try:
            out = mailbox.revoke(
                session, str(row.mailbox_id), exchange=exchange, actor=principal.email
            )
            revoked += 1 if out.revoked_at_provider else 0
            refused += 0 if out.revoked_at_provider else 1
        except LookupError:
            # The mailbox went away between the SELECT above and the revoke.
            # Nothing to do and nothing to report: there is no grant to leave
            # live, which is the only thing `refused` is counting.
            continue
        # Nothing else is caught here, and that is the correction to a wider
        # `except Exception`. `mailbox.revoke` already absorbs *provider*
        # failures and reports them in its return value, so the only
        # exceptions that reach this line are database errors — and swallowing
        # one of those leaves the transaction aborted, which makes every
        # statement after it fail silently and turns "your account was
        # deleted" into a lie. A failure here must reach the route, which
        # answers 503 and deletes nothing.

    sessions = auth.revoke_all_sessions(session, principal.user_id)

    # The audit row for the deletion itself, written *before* the user row goes
    # away: `audit_log.user_id` is not a foreign key, but the actor is the
    # address, and after the delete there is nothing to read it from.
    session.execute(
        text(
            "INSERT INTO audit_log (user_id, actor, action, subject) "
            "VALUES (CAST(:u AS uuid), :actor, 'account_delete', :subject)"
        ),
        {
            "u": principal.user_id,
            "actor": principal.email,
            "subject": _tombstone(principal.email),
        },
    )

    # §11.11: audit entries survive, "reduced to a hashed subject". The trigger
    # from migration 0001 permits an UPDATE of `user_id` and `subject` only,
    # which is exactly this statement and nothing else.
    reduced = len(
        session.execute(
            text(
                """
                UPDATE audit_log
                   SET subject = :tombstone
                 WHERE user_id = CAST(:u AS uuid)
                   AND subject IS DISTINCT FROM :tombstone
                RETURNING audit_id
                """
            ),
            {"u": principal.user_id, "tombstone": _tombstone(principal.email)},
        ).all()
    )

    # Counted before the delete, because afterwards there is no `user_id` left
    # to count them by — which is the whole point of `SET NULL`.
    anonymised = int(
        session.execute(
            text("SELECT count(*) FROM product_event WHERE user_id = CAST(:u AS uuid)"),
            {"u": principal.user_id},
        ).scalar_one()
    )

    # Everything else is the cascade's. See the module docstring for why that
    # is a stronger guarantee than a list of DELETEs here.
    session.execute(
        text("DELETE FROM app_user WHERE user_id = CAST(:u AS uuid)"),
        {"u": principal.user_id},
    )
    return Deleted(
        user_id=principal.user_id,
        mailboxes_revoked=revoked,
        mailboxes_refused=refused,
        sessions_revoked=sessions,
        suppression_rows_kept=kept,
        audit_rows_reduced=reduced,
        product_events_anonymised=anonymised,
    )


def _tombstone(email: str) -> str:
    """What an audit row says about a deleted account.

    A hash and not the address, so the log remains evidence that *somebody's*
    erasure was honoured without being a copy of what was erased. Prefixed, so
    a reader of the log knows why the subject is unreadable rather than
    assuming the row is corrupt.
    """
    return "deleted:" + hashlib.sha256(email.strip().lower().encode()).hexdigest()[:32]
