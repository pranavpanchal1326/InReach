"""§11.5 — the recipient's two routes, and what honouring them actually costs.

The test this file exists for is
`test_an_unsubscribe_removes_the_company_from_retrieval`. Everything else is
mechanism; that one is the product claim. A one-click unsubscribe that only
wrote a row would be a promise kept in the database and broken in the next
tick — the company would come back up the funnel, a draft would be generated,
and the only thing standing between the recipient and a second email would be
a check somebody remembered to write in the send path.

Suppression is honoured **inside M3's retrieval arms** instead, so the company
stops being a candidate at all. This file joins the two milestones end to end
and asserts exactly that.
"""

from __future__ import annotations

import hashlib

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.account import consent
from margin.handlers import handler_for
from margin.retrieval import search as search_mod
from margin.work import Lease

PAYMENTS = "razorpay webhook replay idempotency for payments"
RECIPIENT = "founder@acme.invalid"


# ════════════════════════════════════════════════════════════════════════
# fixtures: a company, a founder, an address, and a sent message
# ════════════════════════════════════════════════════════════════════════


def _company(session: Session, name: str, description: str, domain: str) -> str:
    entity = session.execute(
        text(
            "INSERT INTO entity (kind, canonical_name) VALUES ('company', :n) "
            "RETURNING entity_id"
        ),
        {"n": name},
    ).scalar_one()
    return str(
        session.execute(
            text(
                "INSERT INTO company (entity_id, name, domain, description) "
                "VALUES (:e, :n, :dom, :d) RETURNING company_id"
            ),
            {"e": entity, "n": name, "dom": domain, "d": description},
        ).scalar_one()
    )


def _founder(session: Session, company_id: str, address: str) -> str:
    entity = session.execute(
        text(
            "INSERT INTO entity (kind, canonical_name) VALUES ('person', :n) "
            "RETURNING entity_id"
        ),
        {"n": address},
    ).scalar_one()
    person = session.execute(
        text(
            "INSERT INTO person (entity_id, name, public_role) "
            "VALUES (:e, :n, 'founder') RETURNING person_id"
        ),
        {"e": entity, "n": address.split("@")[0]},
    ).scalar_one()
    session.execute(
        text(
            "INSERT INTO affiliation (person_id, company_id, role, valid_from) "
            "VALUES (:p, CAST(:c AS uuid), 'founder', current_date)"
        ),
        {"p": person, "c": company_id},
    )
    session.execute(
        text(
            "INSERT INTO email_candidate (person_id, address, address_sha256, status, "
            "        confidence, found_via) "
            "VALUES (:p, :a, :h, 'inferred', 0.6, 'pattern')"
        ),
        {"p": person, "a": address, "h": consent.address_hash(address)},
    )
    return str(person)


@pytest.fixture
def outreach(session: Session, make_user) -> dict[str, str]:
    """One user who has sent one message to one founder, with a token.

    Built with raw SQL rather than through the send path because that path is
    M8: this is the state the recipient's click arrives in, however it got
    there.
    """
    user = make_user("sender@example.invalid")
    company = _company(session, "Acme Payments", PAYMENTS, "acme.invalid")
    person = _founder(session, company, RECIPIENT)
    profile = session.execute(
        text("INSERT INTO profile (user_id, version) VALUES (CAST(:u AS uuid), 1) "
             "RETURNING profile_id"),
        {"u": user},
    ).scalar_one()
    mailbox_id = session.execute(
        text(
            "INSERT INTO mailbox (user_id, provider, address, status) "
            "VALUES (CAST(:u AS uuid), 'gmail', 'sender@gmail.invalid', 'connected') "
            "RETURNING mailbox_id"
        ),
        {"u": user},
    ).scalar_one()
    draft = session.execute(
        text(
            "INSERT INTO draft (user_id, person_id, profile_id, state, model) "
            "VALUES (CAST(:u AS uuid), :p, :pr, 'sent', 'test') RETURNING draft_id"
        ),
        {"u": user, "p": person, "pr": profile},
    ).scalar_one()
    thread = session.execute(
        text(
            "INSERT INTO thread (user_id, person_id, state) "
            "VALUES (CAST(:u AS uuid), :p, 'open') RETURNING thread_id"
        ),
        {"u": user, "p": person},
    ).scalar_one()
    outbox = session.execute(
        text(
            "INSERT INTO outbox (user_id, mailbox_id, draft_id, recipient, state, "
            "        idempotency_key, unsubscribe_token, thread_id) "
            "VALUES (CAST(:u AS uuid), :m, :d, :r, 'sent', 'k1', 'tok-123', :t) "
            "RETURNING outbox_id"
        ),
        {"u": user, "m": mailbox_id, "d": draft, "r": RECIPIENT, "t": thread},
    ).scalar_one()
    session.commit()
    return {
        "user": user,
        "company": company,
        "person": person,
        "thread": str(thread),
        "outbox": str(outbox),
        "token": "tok-123",
    }


def _embed_all(session: Session) -> None:
    session.commit()
    handler_for("embed")(
        session,
        Lease(work_id=1, kind="embed", subject_id=None, user_id=None,
              priority=7, payload={}, attempts=1),
    )


# ════════════════════════════════════════════════════════════════════════
# the claim
# ════════════════════════════════════════════════════════════════════════


def test_an_unsubscribe_removes_the_company_from_retrieval(
    session: Session, outreach: dict[str, str]
) -> None:
    """§11.5, end to end, across M3 and M4.

    Before the click the company is a candidate. After it, the same query with
    the same corpus returns nothing — not because the send path checked a list,
    but because the company is no longer retrievable. That is the difference
    between a suppression list and a suppression *mechanism*.
    """
    _embed_all(session)
    before = search_mod.retrieve(session, "webhook replay payments")
    assert [c.name for c in before.candidates] == ["Acme Payments"]

    out = consent.unsubscribe(session, outreach["token"])
    session.commit()
    assert out.found and out.recipient_suppressed

    after = search_mod.retrieve(session, "webhook replay payments")
    assert after.candidates == []


def test_the_company_stays_gone_in_both_arms(
    session: Session, outreach: dict[str, str]
) -> None:
    """Not a side effect of one arm.

    The lexical arm and the dense arm apply the exclusion separately (M3), so a
    refactor that fixed one would leave the other serving the company. Driving
    the weight to each extreme puts one arm in charge of the ordering at a
    time.
    """
    _embed_all(session)
    consent.unsubscribe(session, outreach["token"])
    session.commit()
    for w_lex in (0.0, 1.0):
        report = search_mod.retrieve(session, "webhook replay payments", w_lex=w_lex)
        assert report.candidates == [], f"w_lex={w_lex} still served the company"


def test_an_unsubscribe_closes_the_thread(
    session: Session, outreach: dict[str, str]
) -> None:
    """§11.4's follow-up is driven by thread state, so a recipient who said
    stop must not leave an open thread behind for the nudge to find."""
    out = consent.unsubscribe(session, outreach["token"])
    session.commit()
    assert out.thread_closed is True
    state = session.execute(
        text("SELECT state FROM thread WHERE thread_id = CAST(:t AS uuid)"),
        {"t": outreach["thread"]},
    ).scalar_one()
    assert state == "closed"


def test_suppression_is_global_across_users(
    session: Session, outreach: dict[str, str], make_user
) -> None:
    """§11.1: "suppression is global".

    The second user never contacted this founder and has no say in it. A
    per-user suppression list would mean an opt-out buys the recipient nothing
    but a pause from one stranger.
    """
    consent.unsubscribe(session, outreach["token"])
    session.commit()
    _embed_all(session)
    report = search_mod.retrieve(session, "webhook replay payments")
    assert report.candidates == []
    # And the row carries no user id at all, which is what makes it global
    # rather than globally-applied-by-convention.
    (row,) = session.execute(text("SELECT * FROM suppression")).all()
    assert "user_id" not in row._mapping


def test_the_address_is_stored_as_a_hash(session: Session, outreach: dict[str, str]) -> None:
    """A suppression list is a list of people who asked not to be contacted.
    Holding it in plaintext would make the opt-out itself the largest
    collection of verified addresses in the database."""
    consent.unsubscribe(session, outreach["token"])
    session.commit()
    (row,) = session.execute(text("SELECT * FROM suppression")).all()
    assert row.address_sha256 == hashlib.sha256(RECIPIENT.encode()).hexdigest()
    assert RECIPIENT not in repr(dict(row._mapping))


# ════════════════════════════════════════════════════════════════════════
# the route's discretion
# ════════════════════════════════════════════════════════════════════════


def test_an_unsubscribe_is_idempotent(session: Session, outreach: dict[str, str]) -> None:
    first = consent.unsubscribe(session, outreach["token"])
    session.commit()
    second = consent.unsubscribe(session, outreach["token"])
    session.commit()
    assert first.already_suppressed is False
    assert second.already_suppressed is True
    assert second.recipient_suppressed is True  # still true: they *are* suppressed
    assert (
        int(session.execute(text("SELECT count(*) FROM suppression")).scalar_one()) == 1
    )


def test_an_unknown_token_is_indistinguishable_from_a_spent_one(
    session: Session, outreach: dict[str, str]
) -> None:
    """The route takes no session, so anybody holding a token can call it —
    which is the point of RFC 8058. A response that distinguished a valid
    token from an invalid one would make the link a lookup service for the
    outbox."""
    unknown = consent.unsubscribe(session, "no-such-token")
    assert unknown == consent.Unsubscribed(False, False, False, False)


@pytest.mark.parametrize("token", ["", "   ", None])
def test_an_empty_token_is_refused_quietly(session: Session, token) -> None:
    assert consent.unsubscribe(session, token).found is False


def test_the_result_names_nobody(session: Session, outreach: dict[str, str]) -> None:
    """A deliberate omission, asserted: no address, no user id, no draft id.

    An unsubscribe response that disclosed whose outreach it ended would turn
    a recipient's own opt-out link into a way to find out who had bought their
    address.
    """
    out = consent.unsubscribe(session, outreach["token"])
    rendered = repr(out)
    assert RECIPIENT not in rendered
    assert outreach["user"] not in rendered
    assert outreach["outbox"] not in rendered


def test_an_unsubscribe_is_audited_against_the_outbox_row(
    session: Session, outreach: dict[str, str]
) -> None:
    """Evidence that a request was honoured — not a second copy of the
    recipient's data, which is why the subject is the outbox id."""
    consent.unsubscribe(session, outreach["token"])
    session.commit()
    row = session.execute(
        text("SELECT user_id, actor, action, subject FROM audit_log")
    ).one()
    assert row.action == "unsubscribe"
    assert row.actor == "recipient"
    assert row.subject == outreach["outbox"]
    assert str(row.user_id) == outreach["user"]
    assert RECIPIENT not in repr(dict(row._mapping))


# ════════════════════════════════════════════════════════════════════════
# RFC 8058's headers, and the domain-level opt-out
# ════════════════════════════════════════════════════════════════════════


def test_the_headers_are_what_rfc_8058_requires(session: Session) -> None:
    """One-click means a POST the mail client makes itself, with no landing
    page. `List-Unsubscribe-Post` is the header that says so, and its value is
    fixed by the RFC rather than by us."""
    out = consent.headers(
        token="tok-123", base_url="https://example.invalid/", mailto="stop@example.invalid"
    )
    assert out["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    assert out["List-Unsubscribe"].startswith("<")
    assert "https://example.invalid/u/tok-123" in out["List-Unsubscribe"]
    assert "mailto:stop@example.invalid" in out["List-Unsubscribe"]


def test_the_plain_text_line_carries_the_same_url(session: Session) -> None:
    """Belt and braces for the clients that show no header UI at all."""
    line = consent.plain_text_line(token="tok-123", base_url="https://example.invalid")
    assert "https://example.invalid/u/tok-123" in line


def test_a_domain_opt_out_removes_every_address_at_that_company(
    session: Session, outreach: dict[str, str]
) -> None:
    """§11.5's "nobody at my company" — the request a founder's assistant makes
    once rather than per person."""
    _embed_all(session)
    assert consent.suppress_domain(session, "Acme.Invalid") is True
    session.commit()
    assert search_mod.retrieve(session, "webhook replay payments").candidates == []
    # Normalised on the way in, and idempotent.
    assert consent.suppress_domain(session, "acme.invalid") is False


def test_status_reports_what_is_suppressed_and_why(
    session: Session, outreach: dict[str, str]
) -> None:
    consent.unsubscribe(session, outreach["token"])
    consent.suppress_domain(session, "other.invalid")
    session.commit()
    out = consent.status(session)
    assert out["addresses"] == 1
    assert out["domains"] == 1
    # Counts only. An endpoint that enumerated this table would be the single
    # worst thing in the repository to leak, so `status` reports how many and
    # never which — the assertion is as much about what is absent.
    assert out["unsubscribes"] == 1
    assert not any(RECIPIENT in str(v) for v in out.values())
