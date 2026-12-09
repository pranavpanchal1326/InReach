"""§9.6's erasure, and the tombstone without which it is undone by Tuesday.

> `DELETE /person/{id}` cascades to facts, drafts and embeddings, and writes a
> tombstone so re-ingestion cannot resurrect the record. **The tombstone detail
> matters.** Without it, erasure is undone by the next ingestion run, which
> would be a compliance failure that looks like a bug.

What this file is really testing is a sequence of five claims that are each
easy to assert and hard to keep:

1. the cascade reaches the references that do **not** cascade — a plain delete
   of the `person` row raises, so "it worked" is not evidence;
2. the tombstone is written **per identity**, because a person affiliated to
   two companies is landed under two;
3. **both** writers of the `person` table consult it — the ingest path and a
   colleague's referral — and the second is the pointed one, since a third
   party naming an erased person is not consent they gave;
4. the address survives only as a hash on the permanent suppression list, so
   the address cannot be re-derived from a mail pattern tomorrow (§11.1);
5. what is left behind holds no name: `audit_log`'s subject is a tombstone id
   and the tombstone's own columns are a hash and a count.

And one thing this file asserts about the route rather than the function: a
bare `DELETE /person/{id}` is a **401**. Appendix C used to list the route as
unauthenticated beside `POST /u/{token}`, and the two are not alike — one
carries a 32-byte capability, the other a `person_id` that appears in every
forensics view. The M10 exit report recorded that as a defect in the contract
rather than a deviation from it; Appendix C has since been corrected, so the
document and this test now agree.

The route's authorities are the letter's own `unsubscribe_token`, the cron's
bearer token, and — since M11 — an admin session, which is what makes
`audit_log.actor` able to name a person instead of "the deployment". The token
path is covered here; `tests/test_m11_perimeter.py` covers the other two and
the 401 a signed-in non-admin receives.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import corpus
from margin import facts as facts_mod
from margin.app import app
from margin.ops import erase
from margin.replies import classify as classify_mod
from margin.replies import referral as referral_mod
from margin.replies import thread as thread_mod
from tests.conftest import TEST_TOKEN
from tests.replies import a_reply, a_sent_letter, inbound
from tests.sending import a_profile
from tests.world import build_world

OPERATOR = {"Authorization": f"Bearer {TEST_TOKEN}"}


@pytest.fixture
def client(engine):
    with TestClient(app) as c:
        yield c


def _candidate(session: Session, person_id: str, address: str) -> str:
    digest = hashlib.sha256(address.encode()).hexdigest()
    session.execute(
        text(
            "INSERT INTO email_candidate (person_id, address, address_sha256, status, "
            "                             confidence, found_via) "
            "VALUES (CAST(:p AS uuid), :a, :h, 'guessed', 0.5, 'pattern')"
        ),
        {"p": person_id, "a": address, "h": digest},
    )
    return digest


def _a_fact_about(session: Session, entity_id: str, source_id: str) -> None:
    span = "Their commits appear in the company's public repository."
    facts_mod.assert_many(
        session,
        [
            facts_mod.Claim(
                subject_id=entity_id,
                predicate="commits_to",
                object_json={"repo": "jodo/pgmigrate"},
                valid_from=date.today(),
                source_id=source_id,
                source_url="https://jodo.in/changelog",
                extractor="tests.m10@1",
                confidence=0.9,
                evidence_span=span,
                evidence_hash=hashlib.sha256(span.encode()).hexdigest(),
            )
        ],
    )


def _rows(session: Session, table: str, column: str, value: str) -> int:
    return int(
        session.execute(
            text(f"SELECT count(*) FROM {table} WHERE {column} = CAST(:v AS uuid)"),
            {"v": value},
        ).scalar()
        or 0
    )


# ── 1. the identity, and the hash the guard turns on ────────────────────


def test_the_identity_hash_is_the_one_the_landing_path_resolves_on(session: Session):
    """`corpus._land_person` resolves on `company_id` and `lower(name)`, so the
    guard normalises exactly that far and no further."""
    assert erase.identity_hash("c1", "Ananya Iyer") == erase.identity_hash(
        "c1", "  ananya iyer "
    )
    assert erase.identity_hash("c1", "Ananya Iyer") != erase.identity_hash(
        "c2", "Ananya Iyer"
    )


def test_the_separator_keeps_two_different_pairs_apart(session: Session):
    """A bare concatenation would make `("ab", "c")` and `("a", "bc")` one
    identity — an erasure for one person refusing another."""
    assert erase.identity_hash("ab", "c") != erase.identity_hash("a", "bc")


# ── 2. the cascade ──────────────────────────────────────────────────────


def test_a_plain_person_delete_raises_which_is_why_this_module_exists(
    session: Session, make_user
):
    user_id = make_user()
    world = build_world(session)
    profile_id = a_profile(session, user_id)
    a_sent_letter(
        session, user_id=user_id, person_id=world.person_id, profile_id=profile_id
    )
    with pytest.raises(Exception):
        session.execute(
            text("DELETE FROM person WHERE person_id = CAST(:p AS uuid)"),
            {"p": world.person_id},
        )
    session.rollback()


def test_the_erasure_removes_every_table_the_preview_counted(session: Session, make_user):
    user_id = make_user()
    world = build_world(session)
    profile_id = a_profile(session, user_id)
    sent = a_sent_letter(
        session, user_id=user_id, person_id=world.person_id, profile_id=profile_id
    )
    _candidate(session, world.person_id, "aditi@jodo.in")
    session.execute(
        text(
            "INSERT INTO outreach_event (person_id, user_id, type) "
            "VALUES (CAST(:p AS uuid), CAST(:u AS uuid), 'sent')"
        ),
        {"p": world.person_id, "u": user_id},
    )
    # A fact whose *subject is the person*. `build_world`'s five claims are all
    # about the company, and §9.6's "cascades to facts" is a claim about the
    # person's own facts — so without this the strongest assertion in this test
    # would pass against zero rows.
    _a_fact_about(session, world.person_entity, world.source_id)
    session.commit()

    before = erase.preview(session, world.person_id)
    assert before is not None
    assert before["fact"] > 0 and before["draft"] > 0 and before["outbox"] > 0
    assert before["affiliation"] > 0 and before["outreach_event"] > 0

    out = erase.erase(session, world.person_id, requested_via=erase.VIA_DRILL)
    session.commit()

    assert out.found and out.already_erased is False
    assert out.removed["fact"] == before["fact"]
    assert out.removed["outbox"] == before["outbox"]
    assert erase.preview(session, world.person_id) is None

    for table in (
        "person",
        "affiliation",
        "draft",
        "thread",
        "outreach_event",
        "email_candidate",
    ):
        assert _rows(session, table, "person_id", world.person_id) == 0, table
    assert _rows(session, "fact", "subject_id", world.person_entity) == 0
    assert _rows(session, "outbox", "outbox_id", sent["outbox_id"]) == 0


def test_the_company_the_person_was_affiliated_to_survives(session: Session):
    """The erasure is of a person, not of the shared corpus. `entity` is
    deleted for the *person's* entity only — a cascade that took the company
    with it would delete facts about everyone else who works there."""
    world = build_world(session)
    erase.erase(session, world.person_id, requested_via=erase.VIA_DRILL)
    session.commit()
    assert _rows(session, "company", "company_id", world.company_id) == 1


# ── 3. what is left behind, and what it says ────────────────────────────


def test_the_audit_row_names_a_tombstone_and_not_a_person(session: Session):
    world = build_world(session)
    out = erase.erase(session, world.person_id, requested_via=erase.VIA_OPERATOR)
    session.commit()
    row = (
        session.execute(
            text("SELECT actor, action, subject FROM audit_log WHERE action = 'erasure'")
        )
        .mappings()
        .one()
    )
    assert row["subject"] == f"tombstone:{out.tombstone_id}"
    assert row["actor"] == "recipient:operator"
    assert "Aditi" not in row["subject"] and "jodo" not in row["subject"]


def test_the_tombstone_holds_a_hash_and_a_count_and_nothing_else(session: Session):
    world = build_world(session)
    erase.erase(session, world.person_id, requested_via=erase.VIA_DRILL)
    session.commit()
    columns = {
        r[0]
        for r in session.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                " WHERE table_name = 'person_tombstone'"
            )
        ).all()
    }
    assert columns == {
        "tombstone_id",
        "identity_sha256",
        "requested_via",
        "erased_at",
        "removed",
    }
    row = (
        session.execute(text("SELECT identity_sha256, removed FROM person_tombstone"))
        .mappings()
        .one()
    )
    assert len(row["identity_sha256"]) == 64
    assert row["removed"]["person"] == 1


def test_a_known_address_survives_only_as_a_suppression_hash(session: Session):
    world = build_world(session)
    digest = _candidate(session, world.person_id, "aditi@jodo.in")
    session.commit()

    out = erase.erase(session, world.person_id, requested_via=erase.VIA_CAPABILITY)
    session.commit()
    assert out.addresses_suppressed == 1
    row = (
        session.execute(
            text(
                "SELECT address_sha256, reason FROM suppression "
                " WHERE address_sha256 = :h"
            ),
            {"h": digest},
        )
        .mappings()
        .one()
    )
    assert row["reason"] == erase.REASON_ERASURE
    # The address itself is gone from every table that held it in clear.
    assert (
        session.execute(
            text("SELECT count(*) FROM email_candidate WHERE address = 'aditi@jodo.in'")
        ).scalar()
        == 0
    )


def test_erasing_twice_is_one_tombstone_and_the_second_call_says_nothing_more(
    session: Session,
):
    world = build_world(session)
    first = erase.erase(session, world.person_id, requested_via=erase.VIA_DRILL)
    session.commit()
    second = erase.erase(session, world.person_id, requested_via=erase.VIA_DRILL)
    session.commit()
    assert first.found and not first.already_erased
    # The person is gone, so the id is now indistinguishable from an unknown
    # one — the property `erase` keeps on purpose, so the route cannot become
    # an oracle for which people this corpus holds.
    assert second.found is False
    assert erase.count(session) == 1


def test_an_unknown_person_is_indistinguishable_from_an_erased_one(session: Session):
    out = erase.erase(session, str(uuid.uuid4()), requested_via=erase.VIA_OPERATOR)
    assert out.found is False and out.tombstone_id is None
    assert erase.count(session) == 0


def test_a_person_at_two_companies_gets_a_tombstone_for_each(session: Session):
    """`_land_person` resolves per company, so one tombstone would leave the
    other door open."""
    world = build_world(session)
    other = build_world(session, company="Setu", domain="setu.co", founder="Someone Else")
    session.execute(
        text(
            "INSERT INTO affiliation (person_id, company_id, role, valid_from) "
            "VALUES (CAST(:p AS uuid), CAST(:c AS uuid), 'advisor', CURRENT_DATE)"
        ),
        {"p": world.person_id, "c": other.company_id},
    )
    session.commit()

    out = erase.erase(session, world.person_id, requested_via=erase.VIA_DRILL)
    session.commit()
    assert out.identities == 2
    assert erase.count(session) == 2
    for company_id in (world.company_id, other.company_id):
        assert erase.is_tombstoned(session, company_id, "Aditi Rao")


# ── 4. the two doors into the `person` table ────────────────────────────


def test_an_ingest_will_not_land_an_erased_person_again(session: Session):
    """§9.6's whole point: "re-ingestion cannot resurrect the record".

    The same batch, landed twice through `corpus.land_many`, with an erasure in
    between. It goes through the real landing path on both runs rather than
    writing the company by hand, because the tombstone is keyed on the
    `company_id` the *resolver* picks — and a fixture that inserted a company
    with no blocking key would make the second run create a second company,
    resolve against no tombstone, and pass this test for the wrong reason.
    """
    url = "https://ycombinator.invalid/companies/jodo"
    source_id, _ = facts_mod.record_source(
        session, kind="yc", url=url, robots_ok=True, body="Jodo — founded by Aditi Rao."
    )
    prov = corpus.Provenance(
        source_id=str(source_id),
        source_url=url,
        extractor="tests.m10@1",
        evidence_hash="b" * 64,
    )
    batch = [
        corpus.CompanyRecord(
            name="Jodo",
            domain="jodo.in",
            people=[corpus.PersonRecord(name="Aditi Rao", public_role="CTO")],
        )
    ]

    first = corpus.land_many(session, batch, prov)
    session.commit()
    assert first["people_created"] == 1
    assert first["people_refused_by_tombstone"] == 0
    person_id = str(
        session.execute(
            text("SELECT person_id FROM person WHERE lower(name) = 'aditi rao'")
        ).scalar_one()
    )

    erase.erase(session, person_id, requested_via=erase.VIA_DRILL)
    session.commit()

    second = corpus.land_many(session, batch, prov)
    session.commit()
    assert second["people_refused_by_tombstone"] == 1
    assert second["people_created"] == 0
    # The company is still matched rather than created — the erasure took the
    # person and left the shared corpus alone.
    assert second["companies_created"] == 0 and second["companies_matched"] == 1
    assert (
        session.execute(
            text("SELECT count(*) FROM person WHERE lower(name) = 'aditi rao'")
        ).scalar()
        == 0
    )


def test_a_colleague_cannot_refer_an_erased_person(session: Session, make_user):
    """The more pointed of the two doors. An erasure says this person does not
    want to be in this corpus; a third party naming them in a reply is not
    consent they gave. §11.4's argument for the warrant is about evidence, not
    about authority over somebody else's erasure."""
    user_id = make_user()
    world = build_world(session)
    profile_id = a_profile(session, user_id)

    # Ananya exists at the same company, and is erased.
    ananya_entity = session.execute(
        text(
            "INSERT INTO entity (kind, canonical_name) VALUES ('person', 'Ananya') "
            "RETURNING entity_id"
        )
    ).scalar_one()
    ananya = str(
        session.execute(
            text(
                "INSERT INTO person (entity_id, name, public_role) "
                "VALUES (CAST(:e AS uuid), 'Ananya', 'Head of Platform') "
                "RETURNING person_id"
            ),
            {"e": str(ananya_entity)},
        ).scalar_one()
    )
    session.execute(
        text(
            "INSERT INTO affiliation (person_id, company_id, role, valid_from) "
            "VALUES (CAST(:p AS uuid), CAST(:c AS uuid), 'Head of Platform', CURRENT_DATE)"
        ),
        {"p": ananya, "c": world.company_id},
    )
    session.commit()
    erase.erase(session, ananya, requested_via=erase.VIA_CAPABILITY)
    session.commit()
    assert erase.is_tombstoned(session, world.company_id, "Ananya")

    # The referrer replies, naming her.
    sent = a_sent_letter(
        session, user_id=user_id, person_id=world.person_id, profile_id=profile_id
    )
    message = inbound(
        a_reply(
            body="I'm not the right person — talk to Ananya, she runs platform.",
            in_reply_to=sent["rfc_message_id"],
        )
    )
    found = thread_mod.match(session, message)
    assert found is not None
    message_id = thread_mod.store(session, message, found)
    session.commit()
    ctx = {
        **(thread_mod.read(session, str(message_id)) or {}),
        "outbox_id": sent["outbox_id"],
        "recipient": sent["recipient"],
        "user_name": None,
        "trace_id": "tr_erasure",
        "raw": b"",
    }
    chained = referral_mod.chain(
        session,
        ctx=ctx,
        label=classify_mod.Label(
            klass="referral", confidence=0.9, classifier="tests", why=""
        ),
    )
    session.commit()

    assert chained.refused is not None and "erased" in chained.refused
    assert chained.person_id is None
    assert chained.work_id is None
    assert (
        session.execute(
            text("SELECT count(*) FROM person WHERE lower(name) = 'ananya'")
        ).scalar()
        == 0
    )


# ── 5. the route: two authorities, and no third ─────────────────────────


def test_a_bare_erasure_request_is_unauthorised(client, session: Session):
    world = build_world(session)
    session.commit()
    response = client.delete(f"/person/{world.person_id}")
    assert response.status_code == 401
    assert "data-processing" in response.json()["detail"]
    # And it erased nothing.
    assert _rows(session, "person", "person_id", world.person_id) == 1


def test_the_operator_token_erases(client, session: Session):
    world = build_world(session)
    session.commit()
    body = client.delete(f"/person/{world.person_id}", headers=OPERATOR).json()
    assert body["erased"] is True
    assert body["tombstones_written"] == 1
    assert "suppression" in body["note"]
    assert (
        session.execute(text("SELECT requested_via FROM person_tombstone")).scalar()
        == erase.VIA_OPERATOR
    )


def test_the_token_from_the_letter_erases_the_person_the_letter_names(
    client, session: Session, make_user
):
    """§11.10's promise: a route "reachable without an account". The authority
    is the thing the recipient already holds."""
    user_id = make_user()
    world = build_world(session)
    profile_id = a_profile(session, user_id)
    sent = a_sent_letter(
        session, user_id=user_id, person_id=world.person_id, profile_id=profile_id
    )
    token = session.execute(
        text("SELECT unsubscribe_token FROM outbox WHERE outbox_id = CAST(:o AS uuid)"),
        {"o": sent["outbox_id"]},
    ).scalar_one()
    session.commit()

    body = client.delete(f"/person/{world.person_id}", params={"token": token}).json()
    assert body["erased"] is True
    assert (
        session.execute(text("SELECT requested_via FROM person_tombstone")).scalar()
        == erase.VIA_CAPABILITY
    )


def test_a_valid_token_for_somebody_elses_letter_is_not_authority(
    client, session: Session, make_user
):
    """Checking the signature is not enough; the capability has to name *this*
    person."""
    user_id = make_user()
    mine = build_world(session)
    theirs = build_world(session, company="Setu", domain="setu.co", founder="Other Founder")
    profile_id = a_profile(session, user_id)
    sent = a_sent_letter(
        session, user_id=user_id, person_id=mine.person_id, profile_id=profile_id
    )
    token = session.execute(
        text("SELECT unsubscribe_token FROM outbox WHERE outbox_id = CAST(:o AS uuid)"),
        {"o": sent["outbox_id"]},
    ).scalar_one()
    session.commit()

    assert (
        client.delete(f"/person/{theirs.person_id}", params={"token": token}).status_code
        == 401
    )
    assert erase.count(session) == 0


def test_an_unknown_token_is_unauthorised_rather_than_a_lookup(client, session: Session):
    world = build_world(session)
    session.commit()
    assert (
        client.delete(f"/person/{world.person_id}", params={"token": "nope"}).status_code
        == 401
    )
