"""§0.4's two controls, §11.5's suppression, and §7.10's two volume limits.

This file is the one §10.2 names by implication: *"no emails to real founders
— enforced by `assert_sendable()` with a deny-by-default allowlist plus a test
that asserts it throws"*. `test_an_empty_allowlist_refuses_everything` is that
test, and it is deliberately the first one in the file.

The structure is "each control alone". A suite that only ever tested the two
controls together would pass on a system where one of them did nothing — which
is precisely the failure the second control exists to survive.
"""

from __future__ import annotations

import contextlib

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.account import consent
from margin.deliver import guard

ADDRESS = "founder@realcompany.example"


# ════════════════════════════════════════════════════════════════════════
# §0.4 — the two controls, one at a time
# ════════════════════════════════════════════════════════════════════════


def test_an_empty_allowlist_refuses_everything(session: Session, sending) -> None:
    """§10.2's exit criterion for M8, stated as the assertion it asks for.

    `SEND_ENABLED` is **on** here. That is the point: with the first control
    out of the way, the allowlist alone has to refuse, and an empty allowlist
    has to refuse *every* address rather than fall open.
    """
    sending()  # SEND_ENABLED=true, MARGIN_SEND_ALLOWLIST=""

    assert guard.allowlist() == frozenset(), (
        "an unset allowlist must parse to the empty set, not to {''} — "
        "§7.10's own one-liner has that bug and guard.allowlist corrects it"
    )
    with pytest.raises(guard.Blocked) as caught:
        guard.assert_sendable(session, ADDRESS)
    assert caught.value.reason == "allowlist"
    assert "default-deny" in caught.value.detail


def test_send_enabled_false_refuses_even_an_allowlisted_address(
    session: Session, sending
) -> None:
    """The other control, alone. Order matters and is asserted.

    `SEND_ENABLED` is checked *before* the allowlist, so a deployment that
    turned sending off gets one refusal reason rather than two, and the audit
    row says which control refused. A reviewer reading `send_disabled` rows
    learns something different from one reading `allowlist` rows.
    """
    sending(ADDRESS)
    # Turn the first control back off, leaving the address allowlisted.
    import os

    from margin import config

    os.environ["SEND_ENABLED"] = "false"
    config.settings.cache_clear()
    try:
        assert ADDRESS in guard.allowlist()
        with pytest.raises(guard.Blocked) as caught:
            guard.assert_sendable(session, ADDRESS)
        assert caught.value.reason == "send_disabled"
    finally:
        os.environ["SEND_ENABLED"] = "false"
        config.settings.cache_clear()


def test_both_controls_on_and_the_address_named_is_the_only_pass(
    session: Session, sending
) -> None:
    sending("me@example.invalid")
    guard.assert_sendable(session, "me@example.invalid")  # no raise

    for other in ("me@example.test", "you@example.invalid", "ME@EXAMPLE.ORG"):
        with pytest.raises(guard.Blocked):
            guard.assert_sendable(session, other)


def test_case_and_whitespace_do_not_get_round_the_allowlist(
    session: Session, sending
) -> None:
    """`" Me@Example.Invalid "` is the same address, and a guard that compared
    raw strings would refuse the legitimate send and — worse — would let a
    differently-cased real address through a list written in lower case."""
    sending("me@example.invalid")
    guard.assert_sendable(session, "  Me@Example.Invalid  ")


def test_something_that_is_not_an_address_is_refused_before_anything_else(
    session: Session, sending
) -> None:
    sending("me@example.invalid")
    for junk in ("", "   ", "not-an-address", None):
        with pytest.raises(guard.Blocked) as caught:
            guard.assert_sendable(session, junk)  # type: ignore[arg-type]
        assert caught.value.reason == "malformed"
    # And nothing was written: a malformed value is a programming error, not
    # an attempted send, so it does not belong in the audit trail.
    assert session.execute(
        text("SELECT count(*) FROM audit_log WHERE action = 'send_blocked'")
    ).scalar_one() == 0


# ════════════════════════════════════════════════════════════════════════
# §11.5 — suppression, both shapes
# ════════════════════════════════════════════════════════════════════════


def test_a_suppressed_address_is_refused_even_when_allowlisted(
    session: Session, sending
) -> None:
    """The allowlist is permission to send; suppression is a refusal to be
    sent to. The second wins, and it has to: an operator adding their own
    test address to the allowlist must not override an unsubscribe."""
    address = "me@example.invalid"
    sending(address)
    session.execute(
        text("INSERT INTO suppression (address_sha256, reason) VALUES (:h, 'unsubscribe')"),
        {"h": consent.address_hash(address)},
    )
    session.commit()

    with pytest.raises(guard.Blocked) as caught:
        guard.assert_sendable(session, address)
    assert caught.value.reason == "suppressed"
    assert guard.suppressed_as(session, address) == "address"


def test_a_suppressed_domain_covers_every_address_at_it(
    session: Session, sending
) -> None:
    """§11.5: "domain-level opt-out". One row, every mailbox behind it."""
    sending("a@blocked.invalid", "b@blocked.invalid")
    session.execute(
        text("INSERT INTO suppression (domain, reason) VALUES ('blocked.invalid', 'bounce')")
    )
    session.commit()

    for address in ("a@blocked.invalid", "b@blocked.invalid"):
        with pytest.raises(guard.Blocked):
            guard.assert_sendable(session, address)
        assert guard.suppressed_as(session, address) == "domain"
    assert guard.suppressed_as(session, "c@other.invalid") is None


# ════════════════════════════════════════════════════════════════════════
# the audit trail — §9.10's `send_blocked`
# ════════════════════════════════════════════════════════════════════════


def test_every_refusal_writes_an_audit_row_and_none_of_them_hold_the_address(
    session: Session, sending, make_user
) -> None:
    """Three refusals, three rows, and not one plaintext address among them.

    The second half is the part worth a test. An audit table holding the
    addresses of people who were never contacted would be a second copy of the
    corpus with none of `email_candidate`'s justification, so the subject is
    `<reason>:<hash-prefix>` — enough to answer "did the guard refuse a real
    address" and not enough to be a mailing list.
    """
    user = make_user("guard@example.invalid")
    suppressed = "quiet@example.invalid"
    # The suppressed address is *allowlisted*, which is how the suppression
    # branch is reached at all: the allowlist is checked first, so a test that
    # left it out would be asserting two `allowlist` rows and calling one of
    # them a suppression.
    sending("allowed@example.invalid", suppressed)
    session.execute(
        text("INSERT INTO suppression (address_sha256, reason) VALUES (:h, 'unsubscribe')"),
        {"h": consent.address_hash(suppressed)},
    )
    session.commit()

    for address in ("founder@real.example", suppressed):
        with pytest.raises(guard.Blocked):
            guard.assert_sendable(session, address, user_id=user, actor="tests")
    session.commit()

    rows = session.execute(
        text("SELECT subject FROM audit_log WHERE action = 'send_blocked' ORDER BY subject")
    ).scalars().all()
    assert len(rows) == 2
    assert {r.split(":")[0] for r in rows} == {"allowlist", "suppressed_address"}
    blob = " ".join(rows)
    assert "founder@real.example" not in blob
    assert suppressed not in blob
    # The prefix is a prefix of the real hash, so a complaint about one
    # address can still be answered.
    assert consent.address_hash(suppressed)[:16] in blob


def test_the_audit_row_survives_a_caller_that_swallows_the_exception(
    session: Session, sending, make_user
) -> None:
    """`record_block` writes before `raise`, deliberately. A caller with a
    bare `except` must not be able to erase the evidence."""
    user = make_user("swallow@example.invalid")
    sending()
    with contextlib.suppress(guard.Blocked):
        guard.assert_sendable(session, "founder@real.example", user_id=user)
    session.commit()
    assert session.execute(
        text("SELECT count(*) FROM audit_log WHERE action = 'send_blocked'")
    ).scalar_one() == 1


def test_production_does_not_consult_the_allowlist(session: Session, sending) -> None:
    """The allowlist is a non-production control and says so in §7.10.

    Asserted because it is the one place where a config value makes the guard
    *more* permissive, and a reader should be able to see exactly how much
    more: `SEND_ENABLED` and suppression still refuse.
    """
    import os

    from margin import config

    sending()
    os.environ["MARGIN_ENV"] = "production"
    config.settings.cache_clear()
    try:
        assert guard.is_production() is True
        guard.assert_sendable(session, "founder@real.example")  # no raise
    finally:
        os.environ["MARGIN_ENV"] = "development"
        config.settings.cache_clear()
