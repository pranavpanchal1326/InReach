"""P3.5 / G7 — one human, two `person` rows, and what that used to cost.

Two people-shaped holes, closed without fusing anybody:

1. **Spelling, within one company.** `corpus._land_person` matched on
   `lower(name)`, so "Rahul Sharma" and "Dr. Rahul Sharma." at the same company
   became two people, each with their own lifetime budget of two letters, and
   an erasure of one did not refuse a re-landing of the other.
   `normalize.person_key` folds accents, punctuation, spacing and a leading
   title, and the landing path, the referral chain and the tombstone all use
   it. Across companies nothing changes: two "Vivek Kumar"s at two companies
   stay two people, because over-merging is the worse error (03-data-model).

2. **One inbox, two person rows.** Pattern-guessed addresses collide: the dev
   corpus has 14 addresses (`choraria@…`, `agarwal@…`) shared by two
   co-founders with a surname in common. They are different humans and must
   not be merged — but the inbox is one inbox, and §11.7 is a promise to the
   recipient. So the guard also counts letters per address.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import corpus, normalize
from margin import facts as facts_mod
from margin.deliver import guard
from margin.ops import erase
from tests.sending import a_draft, a_profile, connect_mailbox
from tests.world import build_world

SHARED = "choraria@infinity.example"


# ════════════════════════════════════════════════════════════════════════
# the key
# ════════════════════════════════════════════════════════════════════════


@pytest.mark.no_db
@pytest.mark.parametrize(
    "spelling",
    [
        "Rahul Sharma",
        "rahul sharma",
        "  Rahul   Sharma ",
        "Rahul Sharma.",
        "Dr. Rahul Sharma",
        "Dr Rahul Sharma",
        "Shri Rahul Sharma",
        "Mr. Rahul-Sharma",
        "Ráhul Shármá",
    ],
)
def test_every_spelling_of_one_name_has_one_key(spelling: str) -> None:
    assert normalize.person_key(spelling) == "rahul sharma"


@pytest.mark.no_db
@pytest.mark.parametrize(
    ("a", "b"),
    [
        # An initial is not a name: "R. Sharma" may be Rahul or Ritu.
        ("R. Sharma", "Rahul Sharma"),
        # "Sri" is a given name far more often than it is a title here.
        ("Sri Harsha Reddy", "Harsha Reddy"),
        # Siblings, the case the shared-address data is full of.
        ("Sidharth Choraria", "Sourav Choraria"),
    ],
)
def test_the_key_does_not_fuse_different_people(a: str, b: str) -> None:
    assert normalize.person_key(a) != normalize.person_key(b)


@pytest.mark.no_db
def test_the_key_is_idempotent_and_never_strips_a_name_to_nothing() -> None:
    for raw in ("Dr. Rahul Sharma", "Dr", "Prof.", "Ms Ananya", "Ráhul"):
        once = normalize.person_key(raw)
        assert normalize.person_key(once) == once
    assert normalize.person_key("Dr") == "dr"
    assert normalize.person_key("Ms Ananya") == "ananya"
    assert normalize.person_key("") == ""
    assert normalize.person_key(None) == ""


# ════════════════════════════════════════════════════════════════════════
# landing
# ════════════════════════════════════════════════════════════════════════


def _prov(session: Session, slug: str) -> corpus.Provenance:
    url = f"https://ycombinator.invalid/companies/{slug}"
    source_id, _ = facts_mod.record_source(
        session, kind="yc", url=url, robots_ok=True, body=f"{slug} founders"
    )
    return corpus.Provenance(
        source_id=str(source_id), source_url=url, extractor="tests.p35@1", evidence_hash="c" * 64
    )


def _land(session: Session, company: str, domain: str, *names: str) -> dict:
    out = corpus.land_many(
        session,
        [
            corpus.CompanyRecord(
                name=company,
                domain=domain,
                people=[corpus.PersonRecord(name=n, public_role="Founder") for n in names],
            )
        ],
        _prov(session, domain.split(".")[0]),
    )
    session.commit()
    return out


def _people_named(session: Session, key: str) -> int:
    rows = session.execute(text("SELECT name FROM person")).scalars().all()
    return sum(1 for n in rows if normalize.person_key(n) == key)


def _person_id(session: Session, key: str) -> str:
    for pid, name in session.execute(text("SELECT person_id, name FROM person")).all():
        if normalize.person_key(name) == key:
            return str(pid)
    raise AssertionError(f"no person with key {key!r}")


def test_a_respelling_at_the_same_company_is_the_same_person(session: Session) -> None:
    first = _land(session, "Kitekite", "kitekite.in", "Rahul Sharma")
    second = _land(session, "Kitekite", "kitekite.in", "Dr. Rahul Sharma.")
    assert first["people_created"] == 1
    assert second["people_created"] == 0
    assert _people_named(session, "rahul sharma") == 1


def test_the_same_name_at_another_company_is_still_another_person(session: Session) -> None:
    """Cross-company identity without a strong identifier is not attempted."""
    _land(session, "Kitekite", "kitekite.in", "Vivek Kumar")
    second = _land(session, "Lumen Grid", "lumengrid.in", "Vivek Kumar")
    assert second["people_created"] == 1
    assert _people_named(session, "vivek kumar") == 2


def test_two_founders_at_one_company_stay_two(session: Session) -> None:
    out = _land(session, "Infinity", "infinity.example", "Sidharth Choraria", "Sourav Choraria")
    assert out["people_created"] == 2


# ════════════════════════════════════════════════════════════════════════
# the tombstone
# ════════════════════════════════════════════════════════════════════════


def test_an_erasure_refuses_a_respelling(session: Session) -> None:
    _land(session, "Jodo", "jodo.in", "Aditi Rao")
    erase.erase(session, _person_id(session, "aditi rao"), requested_via=erase.VIA_DRILL)
    session.commit()

    again = _land(session, "Jodo", "jodo.in", "Ms. Aditi  Rao.")
    assert again["people_refused_by_tombstone"] == 1
    assert again["people_created"] == 0
    assert _people_named(session, "aditi rao") == 0


def test_one_erasure_is_still_one_tombstone(session: Session) -> None:
    """The new key replaces the old one on write; it is not written beside it,
    so `erase.count` still counts erasures rather than spellings."""
    _land(session, "Jodo", "jodo.in", "Aditi Rao.")
    erase.erase(session, _person_id(session, "aditi rao"), requested_via=erase.VIA_DRILL)
    session.commit()
    assert erase.count(session) == 1


def test_a_tombstone_written_before_this_change_still_refuses(session: Session) -> None:
    """Tombstones already on disk hold the old `lower(name)` key. They cannot
    be rewritten — they are hashes — so the reader accepts both."""
    _land(session, "Oldco", "oldco.in", "Anchor Person")
    cid = str(
        session.execute(
            text(
                "SELECT a.company_id FROM affiliation a JOIN person p USING (person_id) "
                " WHERE p.name = 'Anchor Person'"
            )
        ).scalar_one()
    )
    legacy = erase.legacy_identity_hash(cid, "Dr. Meera Nair")
    assert legacy != erase.identity_hash(cid, "Dr. Meera Nair")
    session.execute(
        text(
            "INSERT INTO person_tombstone (identity_sha256, requested_via, removed) "
            "VALUES (:h, 'drill', '{}'::jsonb)"
        ),
        {"h": legacy},
    )
    session.commit()
    assert erase.is_tombstoned(session, cid, "Dr. Meera Nair")
    assert erase.is_tombstoned(session, cid, " dr. meera nair ")


# ════════════════════════════════════════════════════════════════════════
# the cap, per inbox
# ════════════════════════════════════════════════════════════════════════


def _founder(session: Session, name: str) -> str:
    entity = str(
        session.execute(
            text(
                "INSERT INTO entity (kind, canonical_name) VALUES ('person', :n) "
                "RETURNING entity_id"
            ),
            {"n": name},
        ).scalar_one()
    )
    return str(
        session.execute(
            text(
                "INSERT INTO person (entity_id, name) VALUES (CAST(:e AS uuid), :n) "
                "RETURNING person_id"
            ),
            {"e": entity, "n": name},
        ).scalar_one()
    )


def _user(session: Session, email: str) -> str:
    return str(
        session.execute(
            text("INSERT INTO app_user (email) VALUES (:e) RETURNING user_id"), {"e": email}
        ).scalar_one()
    )


def _letter(session: Session, *, user_id: str, person_id: str, recipient: str) -> None:
    profile_id = session.execute(
        text("SELECT profile_id FROM profile WHERE user_id = CAST(:u AS uuid) LIMIT 1"),
        {"u": user_id},
    ).scalar() or a_profile(session, user_id)
    draft_id = a_draft(
        session, user_id=user_id, person_id=person_id, profile_id=str(profile_id), state="sent"
    )
    mailbox_id = session.execute(
        text("SELECT mailbox_id FROM mailbox WHERE user_id = CAST(:u AS uuid) LIMIT 1"),
        {"u": user_id},
    ).scalar() or connect_mailbox(session, user_id)
    session.execute(
        text(
            "INSERT INTO outbox (user_id, mailbox_id, idempotency_key, draft_id, "
            "                    recipient, state, unsubscribe_token) "
            "VALUES (CAST(:u AS uuid), CAST(:m AS uuid), :k, CAST(:d AS uuid), "
            "        :r, 'sent', :tok)"
        ),
        {
            "u": user_id,
            "m": str(mailbox_id),
            "k": f"idem-{draft_id}",
            "d": draft_id,
            "r": recipient,
            "tok": f"tok-{draft_id}",
        },
    )
    session.commit()


def _reply_from(session: Session, *, user_id: str, person_id: str, address: str) -> None:
    thread_id = str(
        session.execute(
            text(
                "INSERT INTO thread (user_id, person_id, provider_thread_id, state) "
                "VALUES (CAST(:u AS uuid), CAST(:p AS uuid), :t, 'replied') "
                "RETURNING thread_id"
            ),
            {"u": user_id, "p": person_id, "t": f"th-{person_id}-{address}"},
        ).scalar_one()
    )
    session.execute(
        text(
            "INSERT INTO message (thread_id, direction, rfc_message_id, body_text, "
            "                     from_address, received_at) "
            "VALUES (CAST(:t AS uuid), 'inbound', :m, 'sure', :f, now())"
        ),
        {"t": thread_id, "m": f"<r-{thread_id}@example.invalid>", "f": address},
    )
    session.commit()


@pytest.fixture
def world(session: Session):
    return build_world(session)


def test_one_inbox_behind_two_records_gets_two_letters_not_four(
    session: Session, world, sending
) -> None:
    sending(SHARED)
    sidharth = _founder(session, "Sidharth Choraria")
    sourav = _founder(session, "Sourav Choraria")
    user = _user(session, "inbox-cap@example.invalid")
    _letter(session, user_id=user, person_id=sidharth, recipient=SHARED)
    _letter(session, user_id=user, person_id=sourav, recipient=SHARED)

    # Neither record is capped on its own — one letter each …
    assert guard.lifetime_contacts(session, sidharth).capped is False
    assert guard.lifetime_contacts(session, sourav).capped is False
    # … but the inbox has had two.
    assert guard.inbox_contacts(session, SHARED).capped is True
    with pytest.raises(guard.Blocked) as refused:
        guard.assert_sendable(session, SHARED, person_id=sourav, user_id=user)
    assert refused.value.reason == "lifetime_cap"
    assert "address" in refused.value.detail


def test_the_inbox_count_ignores_case_and_spaces(session: Session, world, sending) -> None:
    a, b = _founder(session, "A Choraria"), _founder(session, "B Choraria")
    user = _user(session, "inbox-case@example.invalid")
    _letter(session, user_id=user, person_id=a, recipient=SHARED.upper())
    _letter(session, user_id=user, person_id=b, recipient=SHARED)
    assert guard.inbox_contacts(session, f"  {SHARED} ").contacts == 2


def test_a_reply_from_the_inbox_lifts_its_cap(session: Session, world, sending) -> None:
    sending(SHARED)
    sidharth = _founder(session, "Sidharth Choraria")
    sourav = _founder(session, "Sourav Choraria")
    user = _user(session, "inbox-reply@example.invalid")
    _letter(session, user_id=user, person_id=sidharth, recipient=SHARED)
    _letter(session, user_id=user, person_id=sourav, recipient=SHARED)
    _reply_from(session, user_id=user, person_id=sidharth, address=SHARED.upper())

    assert guard.inbox_contacts(session, SHARED).capped is False
    guard.assert_sendable(session, SHARED, person_id=sourav, user_id=user)  # no raise


def test_another_inbox_is_unaffected(session: Session, world, sending) -> None:
    sending("sourav@infinity.example")
    sidharth = _founder(session, "Sidharth Choraria")
    sourav = _founder(session, "Sourav Choraria")
    user = _user(session, "inbox-other@example.invalid")
    _letter(session, user_id=user, person_id=sidharth, recipient=SHARED)
    _letter(session, user_id=user, person_id=sidharth, recipient=SHARED)
    guard.assert_sendable(
        session, "sourav@infinity.example", person_id=sourav, user_id=user
    )  # no raise


def test_the_inbox_cap_leaves_an_audit_row_without_the_address(
    session: Session, world, sending
) -> None:
    sending(SHARED)
    a, b = _founder(session, "A Choraria"), _founder(session, "B Choraria")
    user = _user(session, "inbox-audit@example.invalid")
    _letter(session, user_id=user, person_id=a, recipient=SHARED)
    _letter(session, user_id=user, person_id=b, recipient=SHARED)
    with pytest.raises(guard.Blocked):
        guard.assert_sendable(session, SHARED, person_id=b, user_id=user, actor="tests")
    session.commit()
    rows = session.execute(
        text("SELECT subject FROM audit_log WHERE action = 'send_blocked'")
    ).all()
    assert rows, "a refusal that leaves no row cannot be shown to have refused"
    assert all(SHARED not in str(r.subject) for r in rows)
