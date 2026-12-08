"""Fixtures for M9: a letter that was sent, and a reply that answers it.

Two helpers, and the first one is the reason there are two. A reply cannot be
threaded to nothing: §11.4 matches on `In-Reply-To`/`References` against ids
*this system generated*, so every M9 test needs a sent letter with a real
`rfc_message_id` in `outbox` and a `thread` row pointing at it. `a_sent_letter`
writes exactly what `deliver.outbox.mark_sent` writes, and nothing more — if
the two ever diverge, the reply tests stop exercising the path a real send
produces, which is the one failure mode a fixture like this can hide.

`a_reply` builds an RFC 822 message with the headers that matter. Built from
`email.message.EmailMessage` rather than a string template, because the thing
under test is a *parser*, and a fixture that hand-wrote folded headers would be
testing my header-writing rather than the standard library's reading of real
ones.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from email.message import EmailMessage
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

#: The address a test's letters go to. `.invalid` by RFC 2606.
FOUNDER = "founder@acme.invalid"
#: The user's own mailbox.
SELF = "me@example.invalid"


def a_sent_letter(
    session: Session,
    *,
    user_id: str,
    person_id: str,
    profile_id: str,
    recipient: str = FOUNDER,
    rfc_message_id: str | None = None,
    mailbox_id: str | None = None,
) -> dict[str, str]:
    """A `sent` outbox row, its thread, and the outbound message — as `mark_sent`
    writes them. Returns the ids a reply test needs."""
    from tests.sending import a_draft, connect_mailbox

    draft_id = a_draft(
        session, user_id=user_id, person_id=person_id, profile_id=profile_id, state="sent"
    )
    if mailbox_id is None:
        # Reused rather than connected again. `mailbox` is unique on
        # `(user_id, provider, address)`, so a test that sends two letters —
        # which is what a second referrer of the same person needs — would
        # otherwise fail inside the fixture on a constraint that has nothing to
        # do with what it is testing.
        existing = session.execute(
            text(
                "SELECT mailbox_id FROM mailbox WHERE user_id = CAST(:u AS uuid) "
                " ORDER BY mailbox_id LIMIT 1"
            ),
            {"u": user_id},
        ).scalar()
        mailbox_id = str(existing) if existing else connect_mailbox(session, user_id)
    # **Bracketed, because `mark_sent` stores what went out.**
    # `render.message_id` is `email.utils.make_msgid`, which returns `<...>`,
    # and the outbox column holds that verbatim. This fixture used to write the
    # bare form, and because `Inbound.reply_ids` also strips brackets, every
    # test matched while **no real reply could match a real letter** — the two
    # sides were simply in different spellings. `tools/m9.py drill` found it on
    # rows `mark_sent` had written. A fixture that claims to write what
    # production writes has to write it exactly, or it hides the one class of
    # bug only it can hide.
    bare = (rfc_message_id or f"{uuid.uuid4()}@margin.invalid").strip("<>")
    message_id = f"<{bare}>"

    thread_id = str(
        session.execute(
            text(
                "INSERT INTO thread (user_id, person_id, provider_thread_id, state) "
                "VALUES (CAST(:u AS uuid), CAST(:p AS uuid), 'thr_test', 'open') "
                "RETURNING thread_id"
            ),
            {"u": user_id, "p": person_id},
        ).scalar_one()
    )
    outbox_id = str(
        session.execute(
            text(
                """
                INSERT INTO outbox (user_id, mailbox_id, idempotency_key, draft_id,
                                    recipient, state, rfc_message_id, provider_msg_id,
                                    thread_id, unsubscribe_token, sent_at, payload)
                VALUES (CAST(:u AS uuid), CAST(:m AS uuid), :key, CAST(:d AS uuid),
                        :to, 'sent', :mid, :pid, CAST(:t AS uuid), :tok, now(),
                        CAST(:payload AS jsonb))
                RETURNING outbox_id
                """
            ),
            {
                "u": user_id,
                "m": mailbox_id,
                "key": f"key-{uuid.uuid4()}",
                "d": draft_id,
                "to": recipient,
                "mid": message_id,
                "pid": f"prov-{uuid.uuid4().hex[:12]}",
                "t": thread_id,
                "tok": uuid.uuid4().hex,
                "payload": '{"body_text": "the letter"}',
            },
        ).scalar_one()
    )
    session.execute(
        text(
            "INSERT INTO message (thread_id, direction, rfc_message_id, body_text) "
            "VALUES (CAST(:t AS uuid), 'outbound', :mid, 'the letter')"
        ),
        {"t": thread_id, "mid": message_id},
    )
    session.commit()
    return {
        "draft_id": draft_id,
        "mailbox_id": mailbox_id,
        "thread_id": thread_id,
        "outbox_id": outbox_id,
        # The bare form: a test puts this in `In-Reply-To`, and `a_reply`
        # brackets it, exactly as a real client would.
        "rfc_message_id": bare,
        "rfc_message_id_as_stored": message_id,
        "recipient": recipient,
    }


def a_reply(
    *,
    body: str,
    in_reply_to: str | None = None,
    references: str | None = None,
    sender: str = FOUNDER,
    to: str = SELF,
    subject: str = "Re: the billing migration",
    headers: dict[str, str] | None = None,
    message_id: str | None = None,
    html: bool = False,
) -> bytes:
    """One inbound message as bytes. `headers` adds anything — `Auto-Submitted`,
    `Precedence` — so a test can state the header case it is about."""
    message = EmailMessage()
    message["From"] = sender
    message["To"] = to
    message["Subject"] = subject
    message["Message-ID"] = f"<{message_id or uuid.uuid4()}@acme.invalid>"
    message["Date"] = datetime.now(UTC).strftime("%a, %d %b %Y %H:%M:%S +0000")
    if in_reply_to:
        message["In-Reply-To"] = f"<{in_reply_to}>"
    if references:
        message["References"] = references
    for name, value in (headers or {}).items():
        message[name] = value
    if html:
        # **HTML only, with no `text/plain` part.** A multipart message with
        # both would be the ordinary case and `_first_text` is right to prefer
        # the plain part there — the case worth a fixture is the client that
        # sends no plain text at all, where a parser with no fallback reads an
        # empty body and the classifier abstains on a reply that said
        # something.
        message.set_content(
            f"<html><body><p>{body}</p></body></html>", subtype="html"
        )
    else:
        message.set_content(body)
    return message.as_bytes()


def a_dsn(*, original_message_id: str, status: str = "5.1.1", to: str = SELF) -> bytes:
    """An RFC 3464 report about one of our letters.

    Hand-assembled, because `EmailMessage` will not build a `multipart/report`
    with a `message/delivery-status` part without more ceremony than the thing
    being tested deserves. The shape is Gmail's.
    """
    return (
        f"From: Mail Delivery Subsystem <mailer-daemon@googlemail.com>\r\n"
        f"To: {to}\r\n"
        f"Subject: Delivery Status Notification (Failure)\r\n"
        f"Message-ID: <dsn-{uuid.uuid4()}@googlemail.com>\r\n"
        f'Content-Type: multipart/report; report-type=delivery-status; boundary="b1"\r\n'
        f"\r\n"
        f"--b1\r\n"
        f"Content-Type: text/plain; charset=UTF-8\r\n"
        f"\r\n"
        f"Address not found.\r\n"
        f"\r\n"
        f"--b1\r\n"
        f"Content-Type: message/delivery-status\r\n"
        f"\r\n"
        f"Reporting-MTA: dns; googlemail.com\r\n"
        f"\r\n"
        f"Final-Recipient: rfc822; {FOUNDER}\r\n"
        f"Action: failed\r\n"
        f"Status: {status}\r\n"
        f"Diagnostic-Code: smtp; 550-5.1.1 The email account does not exist.\r\n"
        f"\r\n"
        f"--b1\r\n"
        f"Content-Type: text/rfc822-headers\r\n"
        f"\r\n"
        f"Message-ID: <{original_message_id}>\r\n"
        f"Subject: the billing migration\r\n"
        f"\r\n"
        f"--b1--\r\n"
    ).encode()


def inbound(raw: bytes, *, provider_msg_id: str = "p1") -> Any:
    """`parse_rfc822`, named for what a test is doing with it."""
    from margin.replies import inbox as inbox_mod

    return inbox_mod.parse_rfc822(raw, provider_msg_id=provider_msg_id)
