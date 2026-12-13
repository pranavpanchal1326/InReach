"""Fixtures for M8: a mailbox that holds a grant, an open window, a draft.

Three helpers, and each exists because the shortest version of it would make
a test pass against a system that cannot send.

`connect_mailbox` **seals a real refresh token**. `margin.account.mailbox.
token_for` opens a libsodium secretbox and `deliver.outbox._MAILBOX` requires
`refresh_token IS NOT NULL`, so a fixture that inserted a mailbox row without
one would be testing the `no_mailbox` path while appearing to test the send
path — which is the failure mode worth spending eight lines to avoid.

`open_window` opens §11.6's clock for every hour of every day. Not because
the window does not matter — `test_m8_window.py` is entirely about it, and
drives `is_open` with an explicit `now` — but because a test of the *send*
path whose outcome depends on the hour it runs at reports the time of day. The
recipient side needs opening too, and it cannot be done the same way:
`company.hq_timezone` is `NOT NULL DEFAULT 'Asia/Kolkata'` (migration 0001) and
the 08:00–20:00 recipient floor is fixed in code, so the fixture moves the
company instead — see `midday_zone`.

`approved_draft` writes sentences. `outbox.build` refuses a draft with none,
and it is right to: a letter with no body is a Don't-Send refusal.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.account import crypto
from margin.account import mailbox as mailbox_mod

#: Not a credential. It is sealed with `conftest`'s fixed `MAILBOX_KEY` into a
#: database this suite drops, and the only code that opens it hands it to a
#: `Recorder` that writes files.
FAKE_REFRESH_TOKEN = "m8-test-refresh-token-not-a-secret"

#: An address this suite is allowed to "send" to, via the `sending` fixture.
#: `.invalid` by RFC 2606, so a bug that reached a real network could not reach
#: a real person.
SELF_ADDRESS = "me@example.invalid"


def connect_mailbox(
    session: Session,
    user_id: str,
    *,
    address: str = SELF_ADDRESS,
    display_name: str | None = "Aarti Deshpande",
    status: str = "connected",
    warmup_day: int = 21,
) -> str:
    """A mailbox holding a sealed grant, with the ladder's ceiling applied.

    `warmup_day=21` is the top of `WARMUP_LADDER` — 100 a day — because most
    tests are about something other than the ladder and a default of day 1
    would silently cap them at five. `test_m8_room.py` passes a low day on
    purpose.
    """
    ciphertext, nonce = crypto.seal(FAKE_REFRESH_TOKEN)
    cap = mailbox_mod.warmup_cap(warmup_day)
    mailbox_id = str(
        session.execute(
            text(
                """
                INSERT INTO mailbox (user_id, provider, address, display_name, scopes,
                                     status, refresh_token, token_nonce,
                                     warmup_day, daily_cap)
                VALUES (CAST(:u AS uuid), 'gmail', :a, :dn,
                        ARRAY['https://www.googleapis.com/auth/gmail.send',
                              'https://www.googleapis.com/auth/gmail.readonly'],
                        :st, :tok, :nonce, :day, :cap)
                RETURNING mailbox_id
                """
            ),
            {
                "u": user_id,
                "a": address,
                "dn": display_name,
                "st": status,
                "tok": ciphertext,
                "nonce": nonce,
                "day": warmup_day,
                "cap": cap,
            },
        ).scalar_one()
    )
    # The same call `mailbox.connect` makes, and the reason sends are possible
    # at all: `sends_remaining` reads the ledger, not the mailbox row.
    mailbox_mod._apply_send_ceiling(session, user_id)
    session.commit()
    return mailbox_id


def midday_zone(now: datetime | None = None) -> str:
    """A timezone in which it is currently early afternoon.

    §11.6's recipient clock is a fixed 08:00–20:00 and no setting widens it, so
    a test that drives the send path on the **wall** clock — the one that goes
    through `/tick`, which calls the handler with no `now` — cannot be made
    unconditionally open by writing settings. It can be made open by choosing
    where the recipient lives, which is what this does: the fixture company is
    put in whichever fixed-offset zone makes the current moment 12:00 there.

    `Etc/GMT` has POSIX's inverted sign — `Etc/GMT+5` is UTC−5 — which is why
    the sign below looks backwards and is not.
    """
    hour = (now or datetime.now(UTC)).astimezone(UTC).hour
    offset = (12 - hour) % 24
    if offset > 12:
        offset -= 24
    if offset == 0:
        return "Etc/GMT"
    return f"Etc/GMT{'-' if offset > 0 else '+'}{abs(offset)}"


def open_window(session: Session, user_id: str, *, at: datetime | None = None) -> None:
    """Both of §11.6's clocks, open. See the module docstring.

    `at` is the moment the test will claim it is — the `now` it passes to the
    handler. It defaults to the wall clock, which is right for the tests that
    go through `/tick` and cannot inject one.
    """
    session.execute(
        text("UPDATE app_user SET timezone = 'UTC' WHERE user_id = CAST(:u AS uuid)"),
        {"u": user_id},
    )
    session.execute(
        text(
            """
            INSERT INTO user_setting (user_id, send_days, send_window)
            VALUES (CAST(:u AS uuid), CAST('{1,2,3,4,5,6,7}' AS smallint[]),
                    '00:00-23:59:59.999999')
            ON CONFLICT (user_id) DO UPDATE
               SET send_days = EXCLUDED.send_days,
                   send_window = EXCLUDED.send_window
            """
        ),
        {"u": user_id},
    )
    session.execute(
        text("UPDATE company SET hq_timezone = :z"), {"z": midday_zone(at)}
    )
    session.commit()


def a_profile(session: Session, user_id: str, *, version: int = 1) -> str:
    return str(
        session.execute(
            text(
                "INSERT INTO profile (user_id, version) "
                "VALUES (CAST(:u AS uuid), :v) RETURNING profile_id"
            ),
            {"u": user_id, "v": version},
        ).scalar_one()
    )


#: `a_draft`'s body when none is given. Named so a test can address a line by
#: its text rather than repeat it.
DEFAULT_SENTENCES: tuple[str, ...] = (
    "You moved billing from Stripe to Razorpay in March and wrote the "
    "webhook replay path yourself.",
    "I have done the same migration and would like to help with the next one.",
)


def a_draft(
    session: Session,
    *,
    user_id: str,
    person_id: str,
    profile_id: str,
    state: str = "review",
    subject: str | None = "the billing migration",
    sentences: list[str] | None = None,
) -> str:
    """A draft with a subject and a body. `subject=None` is the refusal case."""
    draft_id = str(
        session.execute(
            text(
                "INSERT INTO draft (user_id, person_id, profile_id, state, model, subject) "
                "VALUES (CAST(:u AS uuid), CAST(:p AS uuid), CAST(:pr AS uuid), :s, "
                "        'tests@0', :subj) RETURNING draft_id"
            ),
            {
                "u": user_id,
                "p": person_id,
                "pr": profile_id,
                "s": state,
                "subj": subject,
            },
        ).scalar_one()
    )
    body = sentences if sentences is not None else list(DEFAULT_SENTENCES)
    for ordinal, line in enumerate(body, start=1):
        session.execute(
            text(
                "INSERT INTO draft_sentence (draft_id, ordinal, text) "
                "VALUES (CAST(:d AS uuid), :o, :t)"
            ),
            {"d": draft_id, "o": ordinal, "t": line},
        )
    session.commit()
    return draft_id


def a_lease(
    outbox_id: str, *, user_id: str, work_id: int = 1, payload: dict[str, Any] | None = None
):
    """A `work.Lease` naming one outbox row, without going through the queue.

    The queue's own behaviour is `test_work_leasing.py`'s subject. These tests
    are about what the handler does once it holds a lease, and constructing one
    directly keeps a handler test from failing for a reason in the dispatcher.
    """
    from margin.work import Lease

    return Lease(
        work_id=work_id,
        kind="send",
        subject_id=outbox_id,
        user_id=user_id,
        priority=1,
        payload=payload or {},
        attempts=1,
    )
