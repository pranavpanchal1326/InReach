"""§11.3 — the mailbox: minimal scopes, encryption at rest, warmup, revoke.

§10.2's M4 row asks for "mailbox connect, **revoke verified at Google**,
per-user quota". The emphasis is theirs and it is the hard part: a product can
delete its own row and call the mailbox disconnected while the grant is still
live at the provider. `test_revoke_calls_the_provider_before_deleting_the_row`
and `test_a_provider_failure_leaves_the_grant_visible` are that criterion, and
they are the reason `TokenExchange` is a protocol — §13's "fake the network,
never the database" means the provider is a stub here and the ordering is
observed rather than assumed.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import quota
from margin.account import crypto, mailbox

TOKEN = "1//a-refresh-token-that-is-not-real"


class StubGoogle:
    """Google's half, recorded rather than performed.

    `revoked` is a list and not a flag so a test can assert *what* was sent to
    the provider: a revoke called with the wrong token would be invisible to a
    boolean.
    """

    def __init__(self, *, fail_revoke: bool = False, email: str = "founder@gmail.invalid") -> None:
        self.fail_revoke = fail_revoke
        self.email = email
        self.revoked: list[str] = []
        self.exchanged: list[tuple[str, str]] = []

    def exchange(self, code: str, redirect_uri: str) -> dict[str, Any]:
        self.exchanged.append((code, redirect_uri))
        return {
            "refresh_token": TOKEN,
            "access_token": "ya29.an-access-token",
            "scope": " ".join(mailbox.SCOPES),
            "email": self.email,
        }

    def revoke(self, refresh_token: str) -> None:
        if self.fail_revoke:
            raise RuntimeError("the provider returned 503")
        self.revoked.append(refresh_token)


@pytest.fixture
def user(make_user) -> str:
    return make_user("mailbox@example.invalid")


def _connect(session: Session, user_id: str, **kw: Any) -> mailbox.Connected:
    out = mailbox.connect(session, user_id=user_id, address="founder@gmail.invalid",
                          refresh_token=TOKEN, **kw)
    session.commit()
    return out


# ════════════════════════════════════════════════════════════════════════
# the scopes
# ════════════════════════════════════════════════════════════════════════


def test_the_requested_scopes_are_the_two_the_product_needs(session: Session) -> None:
    """§11.3 names `gmail.send` and `gmail.readonly` and nothing else.

    Asserted as an exact tuple rather than a containment check: a third scope
    added in passing is precisely what this is meant to catch, and
    `scopes >= {send, readonly}` would not catch it.
    """
    assert mailbox.SCOPES == (
        "https://www.googleapis.com/auth/gmail.send",
        "https://www.googleapis.com/auth/gmail.readonly",
    )


def test_the_consent_url_asks_for_offline_access_and_forces_the_screen(
    session: Session,
) -> None:
    out = mailbox.consent_url(redirect_uri="https://example.invalid/cb")
    url = out["url"]
    assert url.startswith(mailbox.GOOGLE_AUTH_URL)
    assert "access_type=offline" in url  # or there is no refresh token at all
    assert "prompt=consent" in url  # the user reads the scopes in Google's words
    assert "include_granted_scopes=false" in url  # no silent re-grant of an old, broader one
    for scope in mailbox.SCOPES:
        assert scope.replace(":", "%3A").replace("/", "%2F") in url
    assert out["state"]


@pytest.mark.parametrize("bad", list(mailbox.FORBIDDEN_SCOPES))
def test_an_over_broad_grant_is_refused_rather_than_filtered(
    session: Session, user: str, bad: str
) -> None:
    """Dropping the scope from what we store would leave the grant at Google
    exactly as broad as it was, and a database that understates what the
    product can do is worse than one that admits it."""
    with pytest.raises(PermissionError, match="over-broad"):
        mailbox.connect(
            session,
            user_id=user,
            address="founder@gmail.invalid",
            refresh_token=TOKEN,
            scopes=[*mailbox.SCOPES, bad],
        )
    session.rollback()
    assert mailbox.listing(session, user) == []


def test_a_mailbox_with_no_grant_is_refused(session: Session, user: str) -> None:
    with pytest.raises(ValueError, match="refresh token"):
        mailbox.connect(
            session, user_id=user, address="founder@gmail.invalid", refresh_token=""
        )


def test_an_unimplemented_provider_is_refused_by_name(session: Session, user: str) -> None:
    with pytest.raises(ValueError, match="not implemented"):
        mailbox.connect(
            session,
            user_id=user,
            address="founder@outlook.invalid",
            refresh_token=TOKEN,
            provider_name="outlook",
        )


# ════════════════════════════════════════════════════════════════════════
# encryption at rest
# ════════════════════════════════════════════════════════════════════════


def test_the_refresh_token_is_not_in_the_database_in_plaintext(
    session: Session, user: str
) -> None:
    """§11.3's "encrypted at rest with a key the application holds".

    The whole row is searched, not just the column that is supposed to hold
    it, because the failure worth catching is a token that leaked into
    `display_name` or an audit subject on its way past.
    """
    _connect(session, user)
    row = session.execute(text("SELECT * FROM mailbox")).one()
    rendered = repr(dict(row._mapping))
    assert TOKEN not in rendered
    assert row.refresh_token is not None
    assert row.token_nonce is not None
    assert bytes(row.refresh_token) != TOKEN.encode()


def test_the_stored_grant_decrypts_back_to_what_was_granted(
    session: Session, user: str
) -> None:
    out = _connect(session, user)
    assert mailbox.token_for(session, out.mailbox_id) == TOKEN


def test_the_same_token_seals_differently_every_time(session: Session) -> None:
    """A fresh nonce per seal. Equal ciphertexts for equal plaintexts would
    tell anybody with read access which two users granted the same token —
    and, worse, would mean the nonce was fixed."""
    first, nonce_a = crypto.seal(TOKEN)
    second, nonce_b = crypto.seal(TOKEN)
    assert first != second
    assert nonce_a != nonce_b
    assert crypto.open_(first, nonce_a) == crypto.open_(second, nonce_b) == TOKEN


def test_a_tampered_row_fails_authentication_rather_than_decrypting(
    session: Session, user: str
) -> None:
    """Authenticated encryption, asserted. A secretbox that returned garbage
    for an altered row would hand a corrupted token to the send path, which
    fails at Google with something unrelated."""
    out = _connect(session, user)
    session.execute(
        text(
            "UPDATE mailbox SET refresh_token = :c WHERE mailbox_id = CAST(:m AS uuid)"
        ),
        {"c": b"\x00" * 60, "m": out.mailbox_id},
    )
    session.commit()
    with pytest.raises(RuntimeError, match="failed authentication"):
        mailbox.token_for(session, out.mailbox_id)


def test_a_missing_key_refuses_to_store_a_grant(
    session: Session, user: str, monkeypatch
) -> None:
    """Not a fallback to plaintext. A deployment that can accept a grant but
    cannot encrypt it must refuse the grant."""
    from margin import config

    monkeypatch.setenv("MAILBOX_KEY", "")
    config.settings.cache_clear()
    try:
        with pytest.raises(crypto.KeyMissing):
            mailbox.connect(
                session, user_id=user, address="a@gmail.invalid", refresh_token=TOKEN
            )
    finally:
        session.rollback()
        config.settings.cache_clear()


def test_the_log_filter_drops_anything_token_shaped() -> None:
    """§9.5's backstop. Not the plan — nothing logs a token — but the plan
    failing must not be the same as the token being logged."""
    assert TOKEN not in crypto.redact(f"exchange returned {TOKEN}")
    assert crypto.redact("Authorization: Bearer abcdef1234567890") != (
        "Authorization: Bearer abcdef1234567890"
    )
    assert "ya29" not in crypto.redact("token=ya29.abcdefghijklmnop")  # gitleaks:allow
    # Idempotent, so a filter applied twice does not mangle its own output.
    once = crypto.redact(f"{TOKEN} and more")
    assert crypto.redact(once) == once


# ════════════════════════════════════════════════════════════════════════
# the warmup ladder, and the per-user quota it drives
# ════════════════════════════════════════════════════════════════════════


def test_the_ladder_is_monotone_and_clamped_at_both_ends() -> None:
    caps = [mailbox.warmup_cap(day) for day in range(0, 40)]
    assert caps == sorted(caps)
    assert mailbox.warmup_cap(0) == mailbox.warmup_cap(1) == mailbox.WARMUP_LADDER[0][1]
    assert mailbox.warmup_cap(999) == mailbox.WARMUP_LADDER[-1][1]


def test_a_new_mailbox_starts_at_the_bottom_of_the_ladder(
    session: Session, user: str
) -> None:
    out = _connect(session, user)
    assert out.warmup_day == 1
    assert out.daily_cap == mailbox.warmup_cap(1)


def test_connecting_sets_the_users_send_ceiling(session: Session, user: str) -> None:
    """§11.3's correction 2: sends are a **per-user** resource.

    A ceiling taken from the platform's budget would tell a user on day one
    that they have a hundred sends left when their own ladder allows five.
    """
    out = _connect(session, user)
    assert quota.remaining(session, mailbox.SEND_RESOURCE, user_id=user) == out.daily_cap


def test_a_second_mailbox_raises_the_ceiling_to_the_sum(
    session: Session, user: str
) -> None:
    """The sum, because a user with two connected mailboxes genuinely can send
    from both — and a ceiling below the ladder's last step would make that step
    unreachable."""
    first = _connect(session, user)
    second = mailbox.connect(
        session,
        user_id=user,
        address="second@gmail.invalid",
        refresh_token=TOKEN + "-2",
    )
    session.commit()
    assert quota.remaining(session, mailbox.SEND_RESOURCE, user_id=user) == (
        first.daily_cap + second.daily_cap
    )


def test_reconnecting_the_same_address_updates_and_restarts_the_warmup(
    session: Session, user: str
) -> None:
    """Deliberate: a reconnect is usually a new grant on a mailbox whose
    reputation this product knows nothing about. Starting at 5 a day costs a
    week; guessing wrong costs a sending identity."""
    first = _connect(session, user)
    mailbox.advance_warmup(session)
    mailbox.advance_warmup(session)
    session.commit()
    assert _warmup_day(session, first.mailbox_id) == 3

    again = mailbox.connect(
        session,
        user_id=user,
        address="founder@gmail.invalid",  # the same address
        refresh_token=TOKEN + "-rotated",
    )
    session.commit()
    assert again.mailbox_id == first.mailbox_id  # one row, not two
    assert again.warmup_day == 1
    assert len(mailbox.listing(session, user)) == 1
    # And the new grant is the one that is stored.
    assert mailbox.token_for(session, again.mailbox_id) == TOKEN + "-rotated"


def _warmup_day(session: Session, mailbox_id: str) -> int:
    return int(
        session.execute(
            text("SELECT warmup_day FROM mailbox WHERE mailbox_id = CAST(:m AS uuid)"),
            {"m": mailbox_id},
        ).scalar_one()
    )


def test_advancing_the_warmup_climbs_the_ladder_and_stops_at_the_top(
    session: Session, user: str
) -> None:
    out = _connect(session, user)
    for _ in range(40):
        mailbox.advance_warmup(session)
    session.commit()
    assert _warmup_day(session, out.mailbox_id) == mailbox.WARMUP_LADDER[-1][0]
    assert quota.remaining(session, mailbox.SEND_RESOURCE, user_id=user) == (
        mailbox.WARMUP_LADDER[-1][1]
    )


def test_a_revoked_mailbox_does_not_climb(session: Session, user: str) -> None:
    out = _connect(session, user)
    session.execute(
        text("UPDATE mailbox SET status = 'error' WHERE mailbox_id = CAST(:m AS uuid)"),
        {"m": out.mailbox_id},
    )
    session.commit()
    assert mailbox.advance_warmup(session)["mailboxes"] == 0
    assert _warmup_day(session, out.mailbox_id) == 1


def test_the_ceiling_is_a_ceiling(session: Session, user: str) -> None:
    """A user on day one cannot charge six sends against a five-send cap.

    This is the assertion that makes the ladder a *limit* rather than a number
    displayed on a settings page.
    """
    out = _connect(session, user)
    assert quota.consume(session, mailbox.SEND_RESOURCE, out.daily_cap, user_id=user)
    assert quota.remaining(session, mailbox.SEND_RESOURCE, user_id=user) == 0
    assert not quota.consume(session, mailbox.SEND_RESOURCE, 1, user_id=user)


def test_one_users_sends_do_not_consume_anothers(session: Session, make_user) -> None:
    a = make_user("a@example.invalid")
    b = make_user("b@example.invalid")
    _connect(session, a)
    mailbox.connect(
        session, user_id=b, address="b@gmail.invalid", refresh_token=TOKEN
    )
    session.commit()
    quota.consume(session, mailbox.SEND_RESOURCE, 5, user_id=a)
    session.commit()
    assert quota.remaining(session, mailbox.SEND_RESOURCE, user_id=a) == 0
    assert quota.remaining(session, mailbox.SEND_RESOURCE, user_id=b) == 5


# ════════════════════════════════════════════════════════════════════════
# §10.2: revoke, verified at the provider
# ════════════════════════════════════════════════════════════════════════


def test_revoke_calls_the_provider_before_deleting_the_row(
    session: Session, user: str
) -> None:
    """The exit criterion. The provider is called **with the real token**, and
    only then does the row go.

    Observing the ordering, not just the outcome: a revoke that deleted first
    and called second would pass an outcome-only test while leaving a live
    grant this product can no longer see.
    """
    out = _connect(session, user)
    stub = StubGoogle()
    result = mailbox.revoke(session, out.mailbox_id, exchange=stub)
    session.commit()

    assert stub.revoked == [TOKEN], "the provider was not called with the grant"
    assert result.revoked_at_provider is True
    assert result.row_deleted is True
    assert mailbox.listing(session, user) == []


def test_a_provider_failure_leaves_the_grant_visible(session: Session, user: str) -> None:
    """Deleting first would leave a live grant this product can no longer see,
    which is strictly worse than an error the user can retry."""
    out = _connect(session, user)
    result = mailbox.revoke(
        session, out.mailbox_id, exchange=StubGoogle(fail_revoke=True)
    )
    session.commit()

    assert result.revoked_at_provider is False
    assert result.row_deleted is False
    (row,) = mailbox.listing(session, user)
    assert row["status"] == "error"
    assert row["holds_grant"] is True  # still there, so a retry can revoke it
    # And a retry, once the provider recovers, finishes the job.
    stub = StubGoogle()
    retried = mailbox.revoke(session, out.mailbox_id, exchange=stub)
    session.commit()
    assert stub.revoked == [TOKEN]
    assert retried.row_deleted is True


def test_revoking_a_mailbox_with_no_grant_deletes_it_and_says_so(
    session: Session, user: str
) -> None:
    out = _connect(session, user)
    session.execute(
        text(
            "UPDATE mailbox SET refresh_token = NULL, token_nonce = NULL, "
            "       status = 'revoked' WHERE mailbox_id = CAST(:m AS uuid)"
        ),
        {"m": out.mailbox_id},
    )
    session.commit()
    stub = StubGoogle()
    result = mailbox.revoke(session, out.mailbox_id, exchange=stub)
    session.commit()
    assert stub.revoked == []  # nothing to revoke, so the provider is not called
    assert result.grant_destroyed is True  # there was never a credential to hold
    assert result.row_deleted is True
    assert "nothing to revoke" in result.detail


def test_a_mailbox_that_has_sent_is_kept_as_a_revoked_tombstone(
    session: Session, user: str
) -> None:
    """§11.3's "delete locally" meets §11.8's forensics, and §11.8 wins.

    `outbox.mailbox_id` is a plain foreign key on purpose: a sent message whose
    sending identity has been deleted is a record that cannot answer the one
    question it exists to answer. So the *grant* is destroyed unconditionally
    — after a revoke the database holds no credential — and the row survives
    as a tombstone when something names it.

    Both halves are asserted, because "the row is still there" is only
    acceptable alongside "and it holds nothing".
    """
    out = _connect(session, user)
    draft = _a_sent_message(session, user, out.mailbox_id)
    assert draft  # the outbox row now references the mailbox

    stub = StubGoogle()
    result = mailbox.revoke(session, out.mailbox_id, exchange=stub)
    session.commit()

    assert stub.revoked == [TOKEN]  # still revoked at the provider
    assert result.grant_destroyed is True
    assert result.row_deleted is False
    assert "name it as their sending mailbox" in result.detail  # and it says why

    (row,) = mailbox.listing(session, user)
    assert row["status"] == "revoked"
    assert row["holds_grant"] is False
    stored = session.execute(
        text("SELECT refresh_token, token_nonce FROM mailbox")
    ).one()
    assert stored.refresh_token is None and stored.token_nonce is None
    # The forensic question the tombstone exists to answer still has an answer.
    assert (
        session.execute(
            text("SELECT count(*) FROM outbox WHERE mailbox_id = CAST(:m AS uuid)"),
            {"m": out.mailbox_id},
        ).scalar_one()
        == 1
    )


def test_a_tombstoned_mailbox_can_be_reconnected(session: Session, user: str) -> None:
    """Which is why keeping the row costs the user nothing: `uq_mailbox_user_id`
    means a reconnect updates this row rather than colliding with it."""
    out = _connect(session, user)
    _a_sent_message(session, user, out.mailbox_id)
    mailbox.revoke(session, out.mailbox_id, exchange=StubGoogle())
    session.commit()

    again = _connect(session, user)
    assert again.mailbox_id == out.mailbox_id
    assert again.warmup_day == 1
    (row,) = mailbox.listing(session, user)
    assert row["status"] == "connected"
    assert row["holds_grant"] is True


def _a_sent_message(session: Session, user_id: str, mailbox_id: str) -> str:
    """One `outbox` row naming this mailbox, which is what makes the row
    referenced. Built with raw SQL because the send path is M8."""
    entity = session.execute(
        text(
            "INSERT INTO entity (kind, canonical_name) VALUES ('person', 'F') "
            "RETURNING entity_id"
        )
    ).scalar_one()
    person = session.execute(
        text("INSERT INTO person (entity_id, name) VALUES (:e, 'F') RETURNING person_id"),
        {"e": entity},
    ).scalar_one()
    profile = session.execute(
        text(
            "INSERT INTO profile (user_id, version) VALUES (CAST(:u AS uuid), 1) "
            "RETURNING profile_id"
        ),
        {"u": user_id},
    ).scalar_one()
    draft = session.execute(
        text(
            "INSERT INTO draft (user_id, person_id, profile_id, state, model) "
            "VALUES (CAST(:u AS uuid), :p, :pr, 'sent', 'test') RETURNING draft_id"
        ),
        {"u": user_id, "p": person, "pr": profile},
    ).scalar_one()
    session.execute(
        text(
            "INSERT INTO outbox (user_id, mailbox_id, draft_id, recipient, state, "
            "        idempotency_key, unsubscribe_token) "
            "VALUES (CAST(:u AS uuid), CAST(:m AS uuid), :d, 'f@acme.invalid', "
            "        'sent', 'k-' || :d, 'u-' || :d) "
        ),
        {"u": user_id, "m": mailbox_id, "d": draft},
    )
    session.commit()
    return str(draft)


def test_revoke_lowers_the_send_ceiling(session: Session, user: str) -> None:
    first = _connect(session, user)
    mailbox.connect(
        session, user_id=user, address="second@gmail.invalid", refresh_token=TOKEN + "-2"
    )
    session.commit()
    mailbox.revoke(session, first.mailbox_id, exchange=StubGoogle())
    session.commit()
    assert quota.remaining(session, mailbox.SEND_RESOURCE, user_id=user) == (
        mailbox.warmup_cap(1)
    )


def test_revoke_writes_an_audit_row(session: Session, user: str) -> None:
    """§9.10's vocabulary already had `mailbox_revoke`; this is the evidence a
    DPDP request would be answered with."""
    out = _connect(session, user)
    mailbox.revoke(session, out.mailbox_id, exchange=StubGoogle(), actor="user@example.invalid")
    session.commit()
    actions = [
        r.action
        for r in session.execute(text("SELECT action FROM audit_log ORDER BY at")).all()
    ]
    assert "mailbox_revoke" in actions


def test_revoking_a_mailbox_that_does_not_exist_is_a_lookup_error(
    session: Session,
) -> None:
    with pytest.raises(LookupError):
        mailbox.revoke(session, "00000000-0000-0000-0000-000000000000")


def test_token_for_refuses_a_mailbox_that_holds_no_grant(
    session: Session, user: str
) -> None:
    out = _connect(session, user)
    session.execute(
        text(
            "UPDATE mailbox SET refresh_token = NULL, token_nonce = NULL "
            " WHERE mailbox_id = CAST(:m AS uuid)"
        ),
        {"m": out.mailbox_id},
    )
    session.commit()
    with pytest.raises(RuntimeError, match="holds no grant"):
        mailbox.token_for(session, out.mailbox_id)


def test_the_listing_never_carries_a_token(session: Session, user: str) -> None:
    _connect(session, user)
    (row,) = mailbox.listing(session, user)
    assert "refresh_token" not in row
    assert "token_nonce" not in row
    assert row["holds_grant"] is True
    assert TOKEN not in repr(row)


def test_advance_warmup_reports_when_it_ran(session: Session, user: str) -> None:
    """`tools/m4.py warmup` prints this, which is the stated mitigation for the
    ladder not being idempotent within a day (see `advance_warmup`'s docstring).
    """
    _connect(session, user)
    out = mailbox.advance_warmup(session, now=datetime(2026, 1, 1, tzinfo=UTC))
    assert out["mailboxes"] == 1
    assert out["at"].startswith("2026-01-01")
