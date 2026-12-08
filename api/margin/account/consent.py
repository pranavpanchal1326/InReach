"""§11.5 — the recipient as a party. One click means one click.

> §9.6 commits to "one-click unsubscribe in every message". Version 3.0 had no
> token, no route, no column and no implementation — a promise in a compliance
> table with no implementation, which reads as done and is worse than an
> admitted gap.

What this module is, concretely:

- `headers()` — the two headers every send must carry. RFC 8058's
  `List-Unsubscribe-Post` is what makes Gmail and Outlook render a native
  control, "so this is a deliverability mechanism before it is a legal one".
- `plain_text_line()` — the visible line in the letter, because the header is
  invisible in clients that do not render it.
- `unsubscribe()` — `POST /u/{token}`: writes `suppression` and closes the
  thread. No login, no confirmation screen.
- `suppress_domain()` — company-level opt-out, which §11.5 says must remove
  the company from *retrieval* and not merely block the send. It already does:
  `margin.retrieval.search` applies both suppression shapes inside both arms of
  the query, so an opted-out company stops appearing rather than appearing with
  a disabled button.

**Suppression is global, and that is the one deliberate exception to §11.1.**
An unsubscribe given to one user binds every user of this system. A recipient
who has said *stop* should not hear from the next person to sign up, and a
per-user suppression list would turn one opt-out into *N* opt-outs they have to
repeat. Migration 0007 grants `INSERT` on `suppression` to the per-user role for
the same reason, and the table is in the shared half of Appendix B.

**The token is in `outbox`, so this module is M8-shaped and M4-complete.**
`outbox.unsubscribe_token` exists in the schema; the send path that mints one
does not exist until M8. Everything here works against a row that is there,
which is why `tests/test_m4_consent.py` inserts one by hand — and why the test
that matters runs the whole loop: unsubscribe, then assert the company has left
retrieval.

**No confirmation screen, ever.** §11.5 is explicit: "anything else is a dark
pattern wearing a compliance badge." The route is a `POST` because RFC 8058
sends one, and it is idempotent, so a mail client that retries does not produce
an error the recipient has to think about.
"""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import logging
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.account import crypto

log = logging.getLogger("margin.account.consent")

#: `suppression.reason`'s CHECK vocabulary, for the two this module writes.
REASON_UNSUBSCRIBE: Final = "unsubscribe"
REASON_MANUAL: Final = "manual"


def address_hash(address: str) -> str:
    """`suppression.address_sha256`, and the same hash `email_candidate` uses.

    Lower-cased and trimmed, nothing more — see `auth.normalise_email` for why
    no dot-stripping: two addresses the receiving server treats as different
    are different here too, and over-canonicalising a suppression would
    silently suppress somebody who never asked.
    """
    return hashlib.sha256((address or "").strip().lower().encode()).hexdigest()


#: Bytes of entropy in an unsubscribe token. A recipient-facing capability URL
#: with no login behind it, so it is sized as a credential: 32 bytes is 43
#: url-safe characters and is not guessable in any number of tries this product
#: could survive serving.
TOKEN_BYTES: Final = 32


def mint_token(*, draft_id: str, recipient: str) -> str:
    """The unsubscribe token for one letter. Deterministic, and unguessable.

    **Derived rather than random, and §7.10 is why.** The token appears in the
    letter — in both headers and in the visible line — so it is part of the
    bytes `body_hash` covers, and `idempotency_key` is
    `sha256(draft_id || recipient || body_hash)`. A token minted from
    `secrets.token_urlsafe` would therefore give the same letter a different
    key on every render, and "a duplicate send is impossible, not unlikely"
    would be false: two approvals of one draft would write two rows and send
    two letters. M8 shipped that bug and `tests/test_m8_outbox.py::
    test_enqueueing_the_same_draft_twice_writes_one_row` is what found it.

    Determinism does not cost secrecy, because the derivation is keyed
    (`crypto.derive`). It does mean the token is stable across a regeneration
    of the same draft to the same recipient, which is correct: it is one
    letter's unsubscribe link, and a recipient who kept the first mail should
    not find a dead link in it.
    """
    digest = crypto.derive(
        "unsubscribe-token:v1", str(draft_id), (recipient or "").strip().lower()
    )
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def headers(*, token: str, base_url: str, mailto: str) -> dict[str, str]:
    """§11.5's two headers. Both, or neither is worth much.

    `List-Unsubscribe` alone is a 1998 header that most clients do not surface;
    it is the `-Post` pair that triggers the native one-click control, and its
    absence is weighed against bulk senders.
    """
    url = f"{base_url.rstrip('/')}/u/{token}"
    return {
        "List-Unsubscribe": f"<{url}>, <mailto:{mailto}>",
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    }


def plain_text_line(*, token: str, base_url: str) -> str:
    """The visible line. Letters are `text/plain` (§11.5), so this is the only
    form a recipient can see in a client that renders no headers."""
    return (
        "If you would rather not hear from me again, this link stops it: "
        f"{base_url.rstrip('/')}/u/{token}"
    )


@dataclasses.dataclass(frozen=True, slots=True)
class Unsubscribed:
    found: bool
    recipient_suppressed: bool
    already_suppressed: bool
    thread_closed: bool


def unsubscribe(session: Session, token: str) -> Unsubscribed:
    """Honour one click. Idempotent, and it never says who the recipient was.

    The return value deliberately carries no address, no user id and no draft
    id. This route takes no session, so anybody holding the token can call it —
    which is the point — and a response that disclosed whose outreach it ended
    would make an unsubscribe link into a lookup service for the outbox.
    """
    row = session.execute(
        text(
            """
            SELECT outbox_id, user_id, recipient, draft_id
              FROM outbox WHERE unsubscribe_token = :t
            """
        ),
        {"t": (token or "").strip()},
    ).first()
    if row is None:
        # Not an error for the caller to distinguish: an invalid token and a
        # spent one must look the same from outside, or the route becomes an
        # oracle for which tokens exist.
        return Unsubscribed(False, False, False, False)

    digest = address_hash(row.recipient)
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
        {"h": digest, "reason": REASON_UNSUBSCRIBE},
    ).first()

    # §11.4's thread, closed. A recipient who said stop must not see a
    # follow-up, and the follow-up is driven by thread state.
    closed = session.execute(
        text(
            """
            UPDATE thread SET state = 'closed', last_event_at = now()
             WHERE user_id = CAST(:u AS uuid)
               AND person_id IN (
                     SELECT ec.person_id FROM email_candidate ec
                      WHERE ec.address_sha256 = :h
               )
               AND state <> 'closed'
            RETURNING thread_id
            """
        ),
        {"u": str(row.user_id), "h": digest},
    ).all()

    # Audit: §9.10's vocabulary gained `unsubscribe` in migration 0007. The
    # subject is the outbox row, not the address — the log is evidence that a
    # request was honoured, not a second copy of the recipient's data.
    session.execute(
        text(
            "INSERT INTO audit_log (user_id, actor, action, subject) "
            "VALUES (CAST(:u AS uuid), 'recipient', 'unsubscribe', :subject)"
        ),
        {"u": str(row.user_id), "subject": str(row.outbox_id)},
    )
    log.info("unsubscribe honoured", extra={"threads_closed": len(closed)})
    return Unsubscribed(
        found=True,
        recipient_suppressed=True,
        already_suppressed=inserted is None,
        thread_closed=bool(closed),
    )


def suppress_domain(session: Session, domain: str, *, reason: str = REASON_MANUAL) -> bool:
    """§11.5's company-level opt-out: "nobody at my company".

    Returns `False` when the domain was already suppressed. Retrieval honours
    this inside both arms of its query (M3), so the company stops appearing in
    lists rather than appearing with a disabled button.
    """
    clean = (domain or "").strip().lower().lstrip("@")
    if not clean or "." not in clean:
        raise ValueError(f"{domain!r} is not a domain")
    row = session.execute(
        text(
            """
            INSERT INTO suppression (domain, reason) VALUES (:d, :reason)
            ON CONFLICT (domain) WHERE domain IS NOT NULL DO NOTHING
            RETURNING suppression_id
            """
        ),
        {"d": clean, "reason": reason},
    ).first()
    return row is not None


def status(session: Session) -> dict[str, Any]:
    """What the suppression list holds, for `/health` and the exit test.

    Counts only. The table is a list of people who asked not to be contacted,
    and an endpoint that enumerated it would be the single worst thing in this
    repository to leak.
    """
    row = session.execute(
        text(
            """
            SELECT count(*) FILTER (WHERE address_sha256 IS NOT NULL) AS addresses,
                   count(*) FILTER (WHERE domain IS NOT NULL)         AS domains,
                   count(*) FILTER (WHERE reason = 'unsubscribe')     AS unsubscribes
              FROM suppression
            """
        )
    ).one()
    return {k: int(v or 0) for k, v in row._mapping.items()}
