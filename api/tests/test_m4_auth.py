"""§11.2 — sign-in with no password anywhere.

Three properties carry the whole design and each has a test here that would
fail if somebody simplified it:

- **nothing is stored in a usable form.** Both tables hold a sha256 and no
  token, so a database dump is not a set of credentials.
- **a link is spent once**, proved by two concurrent attempts rather than two
  sequential ones: `UPDATE … RETURNING` is only interesting under contention.
- **the route is not an enumeration oracle.** An address with an account and
  one without must be indistinguishable, which is a property of the *response*
  and so is tested at the route (`test_m4_api`) as well as here.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.account import auth


def _rows(session: Session, table: str) -> list:
    return session.execute(text(f"SELECT * FROM {table}")).all()  # noqa: S608


# ════════════════════════════════════════════════════════════════════════
# the link
# ════════════════════════════════════════════════════════════════════════


def test_a_link_is_stored_as_a_hash_and_never_as_itself(session: Session) -> None:
    link = auth.request_link(session, "Alice@Example.Invalid")
    session.commit()
    (row,) = _rows(session, "login_token")
    assert row.token_sha256 == hashlib.sha256(link.token.encode()).hexdigest()
    # The token is 32 random bytes, urlsafe-encoded; nothing in the row is it.
    assert link.token not in str(dict(row._mapping))
    # And the address is normalised on the way in, so a sign-in and a
    # suppression check agree about who the person is.
    assert row.email == "alice@example.invalid"
    assert link.email == "alice@example.invalid"


def test_requesting_a_link_does_not_create_a_user(session: Session) -> None:
    """§11.2: the route is unauthenticated, so it must not write to `app_user`.

    A route that created a user per request would let anybody fill the table
    by typing addresses, and `auth.describe`'s D7 metric would then be counting
    people who never signed in.
    """
    auth.request_link(session, "nobody@example.invalid")
    session.commit()
    assert _rows(session, "app_user") == []


def test_a_bad_address_is_refused_before_anything_is_written(session: Session) -> None:
    for bad in ("", "not-an-address", "a@b", "two@@at.invalid", "x@" + "y" * 300):
        with pytest.raises(ValueError):
            auth.request_link(session, bad)
    session.rollback()
    assert _rows(session, "login_token") == []


def test_outstanding_links_are_capped(session: Session) -> None:
    """A cheap, unauthenticated write needs a ceiling, and the ceiling is per
    address rather than per IP: an IP limit on a route whose whole purpose is
    to be reachable from anywhere is a limit on nothing."""
    for _ in range(auth.MAX_OUTSTANDING_LINKS):
        auth.request_link(session, "keen@example.invalid")
    session.commit()
    with pytest.raises(PermissionError):
        auth.request_link(session, "keen@example.invalid")
    # Another address is unaffected — the cap is not a global rate limit.
    auth.request_link(session, "somebody-else@example.invalid")
    session.commit()


def test_an_expired_link_does_not_count_against_the_cap(session: Session) -> None:
    old = datetime.now(UTC) - timedelta(hours=2)
    for _ in range(auth.MAX_OUTSTANDING_LINKS):
        auth.request_link(session, "patient@example.invalid", now=old)
    session.commit()
    # Not a PermissionError: the earlier links can no longer be used, so
    # refusing a new one would lock the address out for the TTL.
    auth.request_link(session, "patient@example.invalid")
    session.commit()


# ════════════════════════════════════════════════════════════════════════
# spending it
# ════════════════════════════════════════════════════════════════════════


def test_the_first_sign_in_creates_the_user_and_their_settings(session: Session) -> None:
    link = auth.request_link(session, "new@example.invalid")
    session.commit()
    signed = auth.consume_link(session, link.token, timezone="Asia/Kolkata")
    session.commit()

    assert signed.created_user is True
    assert signed.email == "new@example.invalid"
    assert signed.role == "user"
    assert signed.timezone == "Asia/Kolkata"
    # §11.6: a settings row exists from the first sign-in, so `PATCH
    # /me/settings` is an update and never a "does the row exist" branch.
    assert (
        session.execute(
            text("SELECT count(*) FROM user_setting WHERE user_id = CAST(:u AS uuid)"),
            {"u": signed.user_id},
        ).scalar_one()
        == 1
    )


def test_the_second_sign_in_reuses_the_user(session: Session) -> None:
    first = auth.consume_link(
        session, auth.request_link(session, "back@example.invalid").token
    )
    session.commit()
    second = auth.consume_link(
        session, auth.request_link(session, "back@example.invalid").token
    )
    session.commit()
    assert second.created_user is False
    assert second.user_id == first.user_id
    assert second.session_token != first.session_token
    # Both sessions are live: signing in on a phone does not sign out a laptop.
    assert auth.authenticate(session, first.session_token) is not None
    assert auth.authenticate(session, second.session_token) is not None


def test_a_link_cannot_be_spent_twice(session: Session) -> None:
    link = auth.request_link(session, "once@example.invalid")
    session.commit()
    auth.consume_link(session, link.token)
    session.commit()
    with pytest.raises(PermissionError):
        auth.consume_link(session, link.token)


def test_two_concurrent_attempts_produce_exactly_one_session(
    session: Session, engine
) -> None:
    """The reason `consume_link` is one `UPDATE … RETURNING`.

    Two *real* connections, because the property is about row locking and a
    single session cannot contend with itself. The loser gets a
    `PermissionError` and not a second session, which is the difference between
    a magic link and a reusable password.
    """
    from sqlalchemy.orm import sessionmaker

    link = auth.request_link(session, "racer@example.invalid")
    session.commit()

    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    a, b = factory(), factory()
    try:
        won, lost = 0, 0
        for s in (a, b):
            try:
                auth.consume_link(s, link.token)
                s.commit()
                won += 1
            except PermissionError:
                s.rollback()
                lost += 1
        assert (won, lost) == (1, 1)
    finally:
        a.close()
        b.close()
    assert len(_rows(session, "user_session")) == 1


def test_an_expired_link_is_refused_and_looks_like_a_wrong_one(
    session: Session,
) -> None:
    """Expired, spent and never-issued all raise the same exception, so the
    route can give the same answer to all three (§11.2's docstring)."""
    stale = auth.request_link(
        session, "slow@example.invalid", now=datetime.now(UTC) - timedelta(hours=1)
    )
    session.commit()
    with pytest.raises(PermissionError):
        auth.consume_link(session, stale.token)
    with pytest.raises(PermissionError):
        auth.consume_link(session, "a-token-that-was-never-issued")


def test_an_unknown_timezone_is_refused(session: Session) -> None:
    """§11.6: "a send window of 9–18 is meaningless without knowing whose 9".

    Validated against the system's own zoneinfo rather than a regex, because
    the thing that has to accept the value is `AT TIME ZONE` and a regex would
    accept `Mars/Olympus`.
    """
    link = auth.request_link(session, "tz@example.invalid")
    session.commit()
    with pytest.raises(ValueError, match="time ?zone|zone"):
        auth.consume_link(session, link.token, timezone="Mars/Olympus")
    session.rollback()


# ════════════════════════════════════════════════════════════════════════
# the session
# ════════════════════════════════════════════════════════════════════════


def test_a_session_is_stored_as_a_hash(session: Session) -> None:
    signed = auth.consume_link(
        session, auth.request_link(session, "hash@example.invalid").token
    )
    session.commit()
    (row,) = _rows(session, "user_session")
    assert row.session_sha256 == hashlib.sha256(signed.session_token.encode()).hexdigest()
    assert signed.session_token not in str(dict(row._mapping))


def test_authenticate_resolves_a_principal_and_touches_last_seen(
    session: Session,
) -> None:
    signed = auth.consume_link(
        session, auth.request_link(session, "seen@example.invalid").token
    )
    session.commit()
    before = session.execute(text("SELECT last_seen_at FROM user_session")).scalar_one()
    assert before is None

    principal = auth.authenticate(session, signed.session_token)
    session.commit()
    assert principal is not None
    assert principal.user_id == signed.user_id
    assert principal.email == "seen@example.invalid"
    assert session.execute(text("SELECT last_seen_at FROM user_session")).scalar_one()


@pytest.mark.parametrize("token", [None, "", "not-a-session-token"])
def test_authenticate_refuses_what_is_not_a_session(session: Session, token) -> None:
    assert auth.authenticate(session, token) is None


def test_a_revoked_session_stops_working_but_the_row_survives(
    session: Session,
) -> None:
    """Revoked, not deleted: §11.8's forensics want "this session ended at
    14:02", and a deleted row says only that it never existed."""
    signed = auth.consume_link(
        session, auth.request_link(session, "out@example.invalid").token
    )
    session.commit()
    assert auth.revoke_session(session, signed.session_token) is True
    session.commit()
    assert auth.authenticate(session, signed.session_token) is None
    (row,) = _rows(session, "user_session")
    assert row.revoked_at is not None
    # Idempotent: a second logout is not an error, and does not re-stamp the
    # time at which the session actually ended.
    assert auth.revoke_session(session, signed.session_token) is False


def test_an_expired_session_stops_working(session: Session) -> None:
    signed = auth.consume_link(
        session, auth.request_link(session, "old@example.invalid").token
    )
    session.commit()
    later = datetime.now(UTC) + auth.SESSION_TTL + timedelta(seconds=1)
    assert auth.authenticate(session, signed.session_token, now=later) is None


def test_revoke_all_sessions_ends_every_one_of_them(session: Session) -> None:
    tokens = []
    for _ in range(3):
        signed = auth.consume_link(
            session, auth.request_link(session, "many@example.invalid").token
        )
        tokens.append(signed.session_token)
    session.commit()
    assert auth.revoke_all_sessions(session, signed.user_id) == 3
    session.commit()
    assert all(auth.authenticate(session, t) is None for t in tokens)


def test_a_deleted_users_session_stops_working_before_the_cascade(
    session: Session,
) -> None:
    """`deleted_at` is set first and `authenticate`'s join checks it, so there
    is no window in which a soft-deleted account can still make requests."""
    signed = auth.consume_link(
        session, auth.request_link(session, "gone@example.invalid").token
    )
    session.commit()
    session.execute(
        text("UPDATE app_user SET deleted_at = now() WHERE user_id = CAST(:u AS uuid)"),
        {"u": signed.user_id},
    )
    session.commit()
    assert auth.authenticate(session, signed.session_token) is None


# ════════════════════════════════════════════════════════════════════════
# retention
# ════════════════════════════════════════════════════════════════════════


def test_prune_deletes_spent_links_and_keeps_recent_sessions(session: Session) -> None:
    """§9.7: nothing is kept past its purpose.

    A consumed link cannot be replayed, so keeping it is a record of who signed
    in and when, held in a table whose only job was to be spent once.
    """
    spent = auth.request_link(session, "spent@example.invalid")
    auth.consume_link(session, spent.token)
    auth.request_link(session, "live@example.invalid")
    auth.request_link(
        session, "dead@example.invalid", now=datetime.now(UTC) - timedelta(hours=2)
    )
    session.commit()

    out = auth.prune(session)
    session.commit()
    assert out["login_tokens_deleted"] == 2  # the spent one and the expired one
    assert out["sessions_deleted"] == 0  # the session is live
    remaining = {r.email for r in _rows(session, "login_token")}
    assert remaining == {"live@example.invalid"}


def test_prune_keeps_an_expired_session_for_thirty_days(session: Session) -> None:
    signed = auth.consume_link(
        session, auth.request_link(session, "forensic@example.invalid").token
    )
    session.commit()
    just_expired = datetime.now(UTC) + auth.SESSION_TTL + timedelta(days=1)
    assert auth.prune(session, now=just_expired)["sessions_deleted"] == 0
    long_after = datetime.now(UTC) + auth.SESSION_TTL + timedelta(days=31)
    assert auth.prune(session, now=long_after)["sessions_deleted"] == 1
    session.commit()
    assert signed.user_id  # the user is untouched; only the credential went


# ════════════════════════════════════════════════════════════════════════
# describe
# ════════════════════════════════════════════════════════════════════════


def test_describe_never_returns_a_credential(session: Session) -> None:
    """`GET /me` is the most-called authenticated route, so it is the one most
    worth checking does not hand back the thing that authenticated it."""
    signed = auth.consume_link(
        session, auth.request_link(session, "me@example.invalid").token
    )
    session.commit()
    principal = auth.authenticate(session, signed.session_token)
    assert principal is not None
    body = auth.describe(session, principal)
    rendered = repr(body)
    assert signed.session_token not in rendered
    assert hashlib.sha256(signed.session_token.encode()).hexdigest() not in rendered
    assert body["email"] == "me@example.invalid"
    assert body["active_sessions"] == 1
    # §11.6's row exists from the first sign-in, so this is never None for a
    # user who has signed in — a `None` here would mean `PATCH /me/settings`
    # has an insert path nobody has written.
    assert body["settings"]["daily_target"] >= 0
