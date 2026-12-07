"""§11.11 — export and erasure, and the two things that survive erasure.

DPDP's access and erasure rights are the easy part to claim and the easy part
to get subtly wrong, in two opposite directions:

- an export that is **missing the bindings** is an export of prose rather than
  of provenance. The product's whole claim about itself is that every sentence
  is bound to a fact with a source; a data export without them hands the user
  the output and keeps the evidence.
- an erasure that is **total** destroys a recipient's opt-out and the evidence
  that the erasure happened. §11.11 keeps `suppression` and reduces
  `audit_log` to a hashed subject for exactly that reason, and both are named
  in the privacy policy rather than discovered by a user later.

Everything below is one of those two properties or the mechanism that delivers
it.
"""

from __future__ import annotations

import hashlib
import json

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.account import auth, consent, portability
from tests.test_m4_mailbox import TOKEN, StubGoogle


@pytest.fixture
def signed_in(session: Session) -> auth.Principal:
    link = auth.request_link(session, "subject@example.invalid")
    signed = auth.consume_link(session, link.token)
    session.commit()
    principal = auth.authenticate(session, signed.session_token)
    assert principal is not None
    return principal


@pytest.fixture
def populated(session: Session, signed_in: auth.Principal) -> dict[str, str]:
    """A user with one of everything the export promises.

    Written as the owner, like `test_m4_rls`'s fixture and for the same reason:
    most of these rows are the control plane's work, and the question here is
    what the *user* gets back afterwards.
    """
    user = signed_in.user_id
    entity = session.execute(
        text(
            "INSERT INTO entity (kind, canonical_name) VALUES ('company', 'Acme') "
            "RETURNING entity_id"
        )
    ).scalar_one()
    company = session.execute(
        text(
            "INSERT INTO company (entity_id, name, domain) "
            "VALUES (:e, 'Acme', 'acme.invalid') RETURNING company_id"
        ),
        {"e": entity},
    ).scalar_one()
    person_entity = session.execute(
        text(
            "INSERT INTO entity (kind, canonical_name) VALUES ('person', 'A Founder') "
            "RETURNING entity_id"
        )
    ).scalar_one()
    person = session.execute(
        text("INSERT INTO person (entity_id, name) VALUES (:e, 'A Founder') "
             "RETURNING person_id"),
        {"e": person_entity},
    ).scalar_one()
    profile = session.execute(
        text("INSERT INTO profile (user_id, version) VALUES (CAST(:u AS uuid), 1) "
             "RETURNING profile_id"),
        {"u": user},
    ).scalar_one()
    session.execute(
        text("INSERT INTO template (user_id, kind, body) "
             "VALUES (CAST(:u AS uuid), 'first_touch', 'hello')"),
        {"u": user},
    )
    mailbox_id = session.execute(
        text(
            "INSERT INTO mailbox (user_id, provider, address, status) "
            "VALUES (CAST(:u AS uuid), 'gmail', 'me@gmail.invalid', 'connected') "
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
    session.execute(
        text("INSERT INTO draft_sentence (draft_id, ordinal, text) "
             "VALUES (:d, 0, 'Congratulations on the round.')"),
        {"d": draft},
    )
    source = session.execute(
        text(
            "INSERT INTO source (kind, url, robots_ok, evidence_hash) "
            "VALUES ('careers', 'https://acme.invalid/jobs', true, repeat('a', 64)) "
            "RETURNING source_id"
        )
    ).scalar_one()
    fact = session.execute(
        text(
            "INSERT INTO fact (fact_id, subject_id, predicate, object_json, valid_from, "
            "        source_id, extractor, confidence, evidence_span, evidence_hash) "
            "VALUES (repeat('f', 64), :e, 'raised', '{}'::jsonb, current_date, :s, "
            "        'test-v1', 0.9, 'span', repeat('a', 64)) RETURNING fact_id"
        ),
        {"e": entity, "s": source},
    ).scalar_one()
    session.execute(
        text("INSERT INTO draft_binding (draft_id, ordinal, fact_id, span_start, span_end) "
             "VALUES (:d, 0, :f, 0, 15)"),
        {"d": draft, "f": fact},
    )
    session.execute(
        text("INSERT INTO gate_result (draft_id, gate, outcome, duration_ms) "
             "VALUES (:d, 'grounding', 'pass', 12)"),
        {"d": draft},
    )
    thread = session.execute(
        text("INSERT INTO thread (user_id, person_id, state) "
             "VALUES (CAST(:u AS uuid), :p, 'open') RETURNING thread_id"),
        {"u": user, "p": person},
    ).scalar_one()
    session.execute(
        text("INSERT INTO message (thread_id, direction, body_text) "
             "VALUES (:t, 'inbound', 'thanks, not now')"),
        {"t": thread},
    )
    outbox = session.execute(
        text(
            "INSERT INTO outbox (user_id, mailbox_id, draft_id, recipient, state, "
            "        idempotency_key, unsubscribe_token, thread_id) "
            "VALUES (CAST(:u AS uuid), :m, :d, 'founder@acme.invalid', 'sent', "
            "        'k1', 'tok-xyz', :t) RETURNING outbox_id"
        ),
        {"u": user, "m": mailbox_id, "d": draft, "t": thread},
    ).scalar_one()
    session.execute(
        text("INSERT INTO outreach_event (user_id, draft_id, person_id, type) "
             "VALUES (CAST(:u AS uuid), :d, :p, 'sent')"),
        {"u": user, "d": draft, "p": person},
    )
    session.execute(
        text("INSERT INTO product_event (user_id, name) "
             "VALUES (CAST(:u AS uuid), 'signed_in')"),
        {"u": user},
    )
    session.execute(
        text(
            "INSERT INTO candidate_score (user_id, person_id, profile_version, "
            "        fit, warrant, receptivity) "
            "VALUES (CAST(:u AS uuid), :p, 1, 0.8, 0.7, 0.6)"
        ),
        {"u": user, "p": person},
    )
    session.commit()
    return {
        "company": str(company),
        "draft": str(draft),
        "outbox": str(outbox),
        "fact": str(fact),
        "mailbox": str(mailbox_id),
        "token": "tok-xyz",
    }


# ════════════════════════════════════════════════════════════════════════
# the export
# ════════════════════════════════════════════════════════════════════════


def test_the_export_carries_every_section_it_promises(
    session: Session, signed_in: auth.Principal, populated: dict[str, str]
) -> None:
    out = portability.export(session, signed_in)
    for section in portability._EXPORT:
        assert section in out, f"the export has no {section} section"
        assert out[section], f"{section} is empty for a user who has one"


def test_the_export_carries_the_bindings(
    session: Session, signed_in: auth.Principal, populated: dict[str, str]
) -> None:
    """The product's whole claim about itself, in the user's own copy.

    §11.8's forensics depend on exactly these rows: a sentence, the fact it
    came from, and where in the sentence it is. An export without them is an
    export of what was written rather than of why.
    """
    out = portability.export(session, signed_in)
    (binding,) = out["draft_bindings"]
    assert binding["draft_id"] == populated["draft"]
    assert binding["fact_id"] == populated["fact"]
    assert (binding["span_start"], binding["span_end"]) == (0, 15)
    (sentence,) = out["draft_sentences"]
    assert sentence["text"] == "Congratulations on the round."


def test_the_export_does_not_carry_the_mailbox_token(
    session: Session, signed_in: auth.Principal, populated: dict[str, str]
) -> None:
    """`holds_grant` is the honest summary of a column whose contents must not
    leave the database — including in the user's own export, because the user
    is not the only one who might end up holding the file."""
    from margin.account import mailbox as mailbox_mod

    mailbox_mod.connect(
        session,
        user_id=signed_in.user_id,
        address="me@gmail.invalid",
        refresh_token=TOKEN,
    )
    session.commit()
    payload = portability.export_bytes(session, signed_in).decode()
    assert TOKEN not in payload
    assert "refresh_token" not in json.loads(payload)["mailboxes"][0]
    assert json.loads(payload)["mailboxes"][0]["holds_grant"] is True


def test_the_export_does_not_carry_the_shared_corpus(
    session: Session, signed_in: auth.Principal, populated: dict[str, str]
) -> None:
    """§11.1: the corpus is "one copy, read by every user" and is not the
    user's to take. The fact ids in the bindings point into it, which is the
    honest middle ground and is what the export's own note says."""
    out = portability.export(session, signed_in)
    assert "companies" not in out
    assert "facts" not in out
    assert "people" not in out
    assert "shared corpus" in out["note"]


def test_the_export_is_json_serialisable_as_it_stands(
    session: Session, signed_in: auth.Principal, populated: dict[str, str]
) -> None:
    """Dates, UUIDs and `Decimal` all appear in these rows, and a file the user
    cannot open is not a data export."""
    payload = portability.export_bytes(session, signed_in)
    reloaded = json.loads(payload)
    assert reloaded["format"] == "margin.export/1"
    assert reloaded["user"]["email"] == "subject@example.invalid"


def test_the_export_contains_no_other_users_rows(
    session: Session, signed_in: auth.Principal, populated: dict[str, str], make_user
) -> None:
    """It runs every query inside `as_user`, so the file contains exactly what
    the policies would serve — which means this is really an assertion that the
    export cannot drift from the RLS boundary."""
    other = make_user("other@example.invalid")
    session.execute(
        text("INSERT INTO template (user_id, kind, body) "
             "VALUES (CAST(:u AS uuid), 'first_touch', 'not yours')"),
        {"u": other},
    )
    session.commit()
    out = portability.export(session, signed_in)
    assert [t["body"] for t in out["templates"]] == ["hello"]


# ════════════════════════════════════════════════════════════════════════
# the erasure
# ════════════════════════════════════════════════════════════════════════


def test_deletion_removes_the_user_and_everything_that_cascades(
    session: Session, signed_in: auth.Principal, populated: dict[str, str]
) -> None:
    portability.delete_account(session, signed_in, exchange=StubGoogle())
    session.commit()

    for table in ("app_user", "profile", "template", "mailbox", "draft",
                  "draft_sentence", "draft_binding", "gate_result", "outbox",
                  "thread", "message", "outreach_event",
                  "candidate_score", "user_setting", "user_session"):
        count = int(session.execute(text(f"SELECT count(*) FROM {table}")).scalar_one())  # noqa: S608
        assert count == 0, f"{table} still holds {count} rows"


def test_deletion_anonymises_the_funnel_events_rather_than_deleting_them(
    session: Session, signed_in: auth.Principal, populated: dict[str, str]
) -> None:
    """The third survivor, and the one that is easiest to ship by accident.

    `product_event` is `ON DELETE SET NULL` (migration 0001), so §11.9's
    activation and retention metrics are not recomputed from a cohort that
    shrinks every time somebody leaves. That is a defensible choice — the row
    that remains says "somebody signed in", not who — but it is only
    defensible if it is *declared*, which is what `product_events_anonymised`
    and the route's note are for. §11.11's claim is that what survives an
    erasure is named in the privacy policy rather than discovered.
    """
    out = portability.delete_account(session, signed_in, exchange=StubGoogle())
    session.commit()
    assert out.product_events_anonymised == 1
    rows = session.execute(text("SELECT user_id, name FROM product_event")).all()
    assert [r.name for r in rows] == ["signed_in"]
    assert rows[0].user_id is None, "the event still names the person who left"


def test_deletion_keeps_the_recipients_opt_out(
    session: Session, signed_in: auth.Principal, populated: dict[str, str]
) -> None:
    """§11.11, and the one place where the user's right and the recipient's
    collide. A recipient who said stop must not be contactable again because
    the person who contacted them closed their account."""
    consent.unsubscribe(session, populated["token"])
    session.commit()
    digest = session.execute(text("SELECT address_sha256 FROM suppression")).scalar_one()

    out = portability.delete_account(session, signed_in, exchange=StubGoogle())
    session.commit()
    assert out.suppression_rows_kept == 1
    assert (
        session.execute(text("SELECT address_sha256 FROM suppression")).scalar_one()
        == digest
    )


def test_deletion_reduces_the_audit_log_rather_than_emptying_it(
    session: Session, signed_in: auth.Principal, populated: dict[str, str]
) -> None:
    """"Audit entries survive, reduced to a hashed subject" (§11.11).

    The log remains evidence that *somebody's* erasure was honoured without
    being a second copy of what was erased. The prefix matters: a reader who
    finds an unreadable subject should know why rather than assume corruption.
    """
    session.execute(
        text(
            "INSERT INTO audit_log (user_id, actor, action, subject) "
            "VALUES (CAST(:u AS uuid), :a, 'approve', 'founder@acme.invalid')"
        ),
        {"u": signed_in.user_id, "a": signed_in.email},
    )
    session.commit()

    out = portability.delete_account(session, signed_in, exchange=StubGoogle())
    session.commit()

    rows = session.execute(text("SELECT action, subject FROM audit_log")).all()
    assert rows, "the audit log was emptied"
    tombstone = "deleted:" + hashlib.sha256(
        signed_in.email.strip().lower().encode()
    ).hexdigest()[:32]
    assert {r.subject for r in rows} == {tombstone}
    assert out.audit_rows_reduced >= 1
    assert "account_delete" in {r.action for r in rows}
    # Nothing readable about the recipient survives in the log.
    assert all("founder@acme.invalid" not in (r.subject or "") for r in rows)


def test_deletion_revokes_at_the_provider_first(
    session: Session, signed_in: auth.Principal
) -> None:
    from margin.account import mailbox as mailbox_mod

    mailbox_mod.connect(
        session, user_id=signed_in.user_id, address="me@gmail.invalid",
        refresh_token=TOKEN,
    )
    session.commit()
    stub = StubGoogle()
    out = portability.delete_account(session, signed_in, exchange=stub)
    session.commit()
    assert stub.revoked == [TOKEN]
    assert out.mailboxes_revoked == 1
    assert out.mailboxes_refused == 0


def test_a_provider_refusal_does_not_block_the_deletion(
    session: Session, signed_in: auth.Principal
) -> None:
    """The judgement that goes the other way from §11.3's single-mailbox
    revoke, and the reason is in `delete_account`'s docstring: there the user
    asked to disconnect one mailbox and can retry, here they have asked to
    leave. Refusing to delete an account because Google is returning 500s
    would hold a person's data hostage to a third party's availability.

    The refusal is counted and named in the response rather than hidden, which
    is what this asserts.
    """
    from margin.account import mailbox as mailbox_mod

    mailbox_mod.connect(
        session, user_id=signed_in.user_id, address="me@gmail.invalid",
        refresh_token=TOKEN,
    )
    session.commit()
    out = portability.delete_account(
        session, signed_in, exchange=StubGoogle(fail_revoke=True)
    )
    session.commit()
    assert out.mailboxes_refused == 1
    assert out.mailboxes_revoked == 0
    assert int(session.execute(text("SELECT count(*) FROM app_user")).scalar_one()) == 0


def test_deletion_revokes_every_session(
    session: Session, signed_in: auth.Principal
) -> None:
    second = auth.consume_link(
        session, auth.request_link(session, "subject@example.invalid").token
    )
    session.commit()
    out = portability.delete_account(session, signed_in, exchange=StubGoogle())
    session.commit()
    assert out.sessions_revoked >= 2
    assert auth.authenticate(session, second.session_token) is None


def test_the_tombstone_is_the_same_for_the_same_address(session: Session) -> None:
    """So two audit rows about one deleted account are recognisably about one
    account, without naming it."""
    assert portability._tombstone("A@B.invalid") == portability._tombstone("a@b.invalid ")
    assert portability._tombstone("a@b.invalid").startswith("deleted:")
    assert "a@b.invalid" not in portability._tombstone("a@b.invalid")
