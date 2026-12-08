"""§11.4's referral chain — "the highest-value event in cold outreach".

> extract the name and role hint → resolve or create a `person` → create an
> `affiliation` to the same company → write an `outreach_event(type='referral')`
> edge → generate a draft **whose warrant is the referral itself**.

Two halves, tested separately because they fail differently.

**The extraction** is conservative, and the asymmetry is why: a missed referral
costs one above-average letter, and a wrong one puts a word that is not a name
into the shared corpus with an affiliation to a real company — after which
something tries to guess its email address. So there are as many tests of what
`extract` *refuses* as of what it finds.

**The chain** is six writes and a queue row, and the one that matters most is
the `was_referred_by` fact: §7.9's gates refuse a sentence that is not bound to
a row in the ledger, so "the warrant is the referral" is a statement about
`fact` or it is nothing.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.replies import classify as classify_mod
from margin.replies import referral as referral_mod
from tests.replies import a_reply, a_sent_letter, inbound
from tests.sending import a_profile
from tests.world import build_world


# ── 1. extraction: what it finds ────────────────────────────────────────


@pytest.mark.parametrize(
    "body,name,trigger",
    [
        ("I'm not the right person — talk to Ananya, she runs platform.", "Ananya", "imperative"),
        ("You should speak with Rohan Mehta about this.", "Rohan Mehta", "imperative"),
        ("Please contact Priya instead.", "Priya", "contact"),
        ("Let me introduce you to Vikram Nair.", "Vikram Nair", "introduce"),
        ("Forwarding this to Meera.", "Meera", "forward"),
        ("Handing this over to Sanjay.", "Sanjay", "handover"),
        ("cc'ing Kavya here.", "Kavya", "cc"),
        ("Deepak is the right person for this.", "Deepak", "best_person"),
        ("Arjun runs our billing team.", "Arjun", "runs"),
    ],
)
def test_the_triggers_that_mean_write_to_somebody_else(body, name, trigger):
    found = referral_mod.extract(body)
    assert found is not None, body
    assert found.name == name
    assert found.trigger == trigger


def test_the_role_hint_is_extracted_and_the_sentence_is_kept(session: Session):
    """§11.4 asks for "the name **and role hint**", and the sentence becomes
    `fact.evidence_span` — so the letter quotes a human being."""
    found = referral_mod.extract(
        "I'm not the right person here — talk to Ananya, she runs platform."
    )
    assert found is not None
    assert found.role_hint == "platform"
    assert "Ananya" in found.evidence_span
    assert found.evidence_span.endswith(".")


def test_an_address_written_out_raises_the_confidence(session: Session):
    with_address = referral_mod.extract(
        "Please contact Ananya (ananya@acme.invalid) about this."
    )
    plain = referral_mod.extract("Please contact Ananya about this.")
    assert with_address is not None and plain is not None
    assert with_address.address == "ananya@acme.invalid"
    assert with_address.confidence > plain.confidence


def test_an_address_written_out_in_the_next_sentence_is_still_theirs(session: Session):
    """The common real phrasing splits the two: "talk to Ananya Iyer, she runs
    platform. Her address is ananya@…". `_sentence_around` is right to end the
    evidence span at the full stop, so the address has to be recovered from the
    rest of the message — and `address_from` records that it was, because
    `_record_address` writes a `confirmed` candidate and the two readings are
    not equally strong."""
    found = referral_mod.extract(
        "I'm not the right person - you should talk to Ananya Iyer, she runs "
        "platform engineering. Her address is ananya@acme.invalid if you want "
        "to write to her directly."
    )
    assert found is not None
    assert found.address == "ananya@acme.invalid"
    assert found.address_from == "body"
    assert found.evidence_span.endswith("platform engineering.")
    assert "ananya@" not in found.evidence_span


def test_an_address_in_the_sentence_outranks_one_further_away(session: Session):
    """The sentence is read first and unconditionally. A message carrying two
    addresses must not have the referral attributed to whichever the regex
    happens to reach first."""
    found = referral_mod.extract(
        "Talk to Ananya Iyer <ananya@acme.invalid> about this. "
        "You can copy me at ananya.pa@acme.invalid too."
    )
    assert found is not None
    assert found.address == "ananya@acme.invalid"
    assert found.address_from == "sentence"


def test_somebody_elses_address_in_the_message_is_not_the_referreds(session: Session):
    """The guard, which is the whole safety of the out-of-sentence match. A
    signature block, a CC'd third party or a company inbox carries a name that
    is not the referred person's, and a `confirmed` candidate is `SENDABLE`
    without a probe — so a letter to Rohan would be delivered to Priya. The
    honest outcome is no address and an `enrich` item, which is what M2's
    waterfall does for everybody else."""
    for body in (
        "You should talk to Rohan Mehta about this."
        # A signature block, two lines down. `chr(10)` rather than an
        # escape, so this file never has to be read for what the backslash is.
        + 2 * chr(10)
        + "Sent from my phone - priya@acme.invalid",
        "Talk to Rohan Mehta about it. Copying sales@acme.invalid for the record.",
        "Please speak with Rohan Mehta. I am at founder@acme.invalid if you need me.",
    ):
        found = referral_mod.extract(body)
        assert found is not None, body
        assert found.name == "Rohan Mehta"
        assert found.address is None, body
        assert found.address_from is None


def test_a_name_too_short_to_identify_anybody_matches_nothing(session: Session):
    """`_MIN_LOCAL_TOKEN` exists because a two-letter token matches half a
    mailbox. "Jo" is a plausible name and "jo" inside "john@…" is not evidence
    that the address is Jo's."""
    found = referral_mod.extract(
        "You should talk to Jo about this. Our team alias is jobs@acme.invalid."
    )
    assert found is not None
    assert found.address is None


def test_an_address_with_no_name_is_refused(session: Session):
    """"Please contact ananya@acme.invalid" names nobody. Deriving "Ananya"
    from the local part would be inventing a name, and the chain's first write
    is a `person` row — so the honest outcome is a refusal, and the sentence is
    still in front of the user in the thread view."""
    assert referral_mod.extract("Please contact ananya@acme.invalid instead.") is None


def test_a_role_hint_that_is_not_a_role_is_dropped(session: Session):
    """A hint becomes `affiliation.role`, which the ranker joins to. A wrong
    title is worse than a missing one — `chain` writes `'unknown'` instead,
    which is a statement about our knowledge and not about their job."""
    found = referral_mod.extract("Deepak is the right person for this.")
    assert found is not None
    assert found.name == "Deepak"
    assert found.role_hint is None


def test_an_imperative_outranks_a_description_of_a_job():
    """"You should talk to X, X runs Y" is attributed to the instruction, not
    to the description — the ordering of `_TRIGGERS`."""
    found = referral_mod.extract("You should talk to Ananya. Ananya runs platform.")
    assert found is not None
    assert found.trigger == "imperative"


# ── 2. extraction: what it refuses, which is the half that protects the corpus


@pytest.mark.parametrize(
    "body",
    [
        # no trigger at all
        "Thanks for the note, I'll have a think.",
        # a trigger with no name
        "You should talk to someone else about this.",
        "Please contact our team.",
        "Forwarding this to the team.",
        # a trigger with a word that is not a name
        "Talk to Support about this.",
        "Please contact HR.",
        "Reach out to Sales instead.",
        # a company, not a person
        "Forwarding this to Acme Technologies Pvt Ltd.",
        # a date
        "Let's talk on Monday.",
        # lower case: a sentence fragment, not a name
        "you should talk to whoever handles billing",
        # digits
        "Please contact Team 4.",
    ],
)
def test_what_extract_refuses(body):
    assert referral_mod.extract(body) is None, body


def test_the_recipient_cannot_refer_themselves(session: Session):
    """Without the exclusion, "I'm not the right person, talk to me next
    quarter" extracts the recipient and the chain writes a duplicate."""
    assert referral_mod.extract("Talk to Aditi next quarter.", exclude=("Aditi Rao",)) is None


def test_the_sender_cannot_be_referred(session: Session):
    """"Talk to Priya" in a reply to Priya is not a referral."""
    assert referral_mod.extract("Please contact Priya Sharma.", exclude=("Priya Sharma",)) is None


def test_the_quoted_letter_is_not_mined_for_names():
    """Our own letter is below the quote marker and routinely names people."""
    body = (
        "Not for me, thanks.\n"
        "\n"
        "On Tue, 10 Mar 2026 at 12:00, Aarti <me@example.invalid> wrote:\n"
        "> You should talk to Ananya about the migration\n"
    )
    assert referral_mod.extract(body) is None


# ── 3. the chain ────────────────────────────────────────────────────────


def _reply_ctx(session: Session, make_user, body: str):
    from margin.replies import thread as thread_mod

    user_id = make_user()
    world = build_world(session)
    profile_id = a_profile(session, user_id)
    sent = a_sent_letter(
        session, user_id=user_id, person_id=world.person_id, profile_id=profile_id
    )
    message = inbound(a_reply(body=body, in_reply_to=sent["rfc_message_id"]))
    found = thread_mod.match(session, message)
    assert found is not None
    message_id = thread_mod.store(session, message, found)
    session.commit()
    ctx = {
        **(thread_mod.read(session, str(message_id)) or {}),
        "outbox_id": sent["outbox_id"],
        "recipient": sent["recipient"],
        "user_name": None,
        "trace_id": "tr_test",
        "raw": b"",
    }
    return ctx, world, sent


REFERRAL = "I'm not the right person — talk to Ananya, she runs platform."


def test_the_chain_writes_every_link(session: Session, make_user):
    ctx, world, _ = _reply_ctx(session, make_user, REFERRAL)
    label = classify_mod.Label(
        klass="referral", confidence=0.85, classifier="tests", why="fixed"
    )
    chained = referral_mod.chain(session, ctx=ctx, label=label)
    session.commit()

    assert chained.refused is None
    assert chained.person_created is True
    assert chained.company_id == world.company_id

    # the person, with no invented `public_role`
    person = (
        session.execute(
            text("SELECT name, public_role FROM person WHERE person_id = CAST(:p AS uuid)"),
            {"p": chained.person_id},
        )
        .mappings()
        .one()
    )
    assert person["name"] == "Ananya"
    # Appendix B's column comment is "nothing inferred": a colleague's
    # description of somebody's job is testimony, not a published role.
    assert person["public_role"] is None

    # the affiliation to the same company, carrying the hint as its role
    role = session.execute(
        text(
            "SELECT role FROM affiliation WHERE person_id = CAST(:p AS uuid) "
            "  AND company_id = CAST(:c AS uuid)"
        ),
        {"p": chained.person_id, "c": world.company_id},
    ).scalar()
    assert role == "platform"

    # the warrant, in the ledger, citing the referrer's own sentence
    fact = (
        session.execute(
            text(
                "SELECT predicate, object_json, evidence_span, extractor, confidence, "
                "       source_id FROM fact WHERE fact_id = :f"
            ),
            {"f": chained.fact_id},
        )
        .mappings()
        .one()
    )
    assert fact["predicate"] == "was_referred_by"
    assert fact["object_json"]["name"] == "Aditi Rao"
    assert "Ananya" in fact["evidence_span"]
    assert fact["extractor"] == "replies.referral/imperative"

    # the source is the reply itself, and we were allowed to read it
    source = (
        session.execute(
            text("SELECT kind, url, robots_ok FROM source WHERE source_id = CAST(:s AS uuid)"),
            {"s": fact["source_id"]},
        )
        .mappings()
        .one()
    )
    assert source["kind"] == "first_party"
    assert source["url"] == f"margin:message:{ctx['message_id']}"
    assert source["robots_ok"] is True

    # the edge §11.4 names
    edge = (
        session.execute(
            text(
                "SELECT person_id, payload FROM outreach_event "
                " WHERE user_id = CAST(:u AS uuid) AND type = 'referral'"
            ),
            {"u": ctx["user_id"]},
        )
        .mappings()
        .one()
    )
    assert str(edge["person_id"]) == chained.person_id
    assert edge["payload"]["referred_by_name"] == "Aditi Rao"
    assert edge["payload"]["warrant_fact_id"] == chained.fact_id

    # §9.10's verb: the only path by which a person enters the corpus on the
    # strength of one sentence in one email
    assert (
        session.execute(
            text("SELECT count(*) FROM audit_log WHERE action = 'referral_recorded'")
        ).scalar()
        == 1
    )

    # and the draft, as a queue row — §7.1: nothing calls the next stage
    queued = (
        session.execute(
            text(
                "SELECT kind, subject_id, user_id, payload FROM work_item "
                " WHERE work_id = :w"
            ),
            {"w": chained.work_id},
        )
        .mappings()
        .one()
    )
    assert queued["kind"] == "generate"
    assert str(queued["subject_id"]) == chained.person_id
    assert queued["payload"]["warrant_fact_id"] == chained.fact_id
    assert queued["payload"]["warrant"] == "referral"


def test_a_referred_address_is_recorded_as_confirmed_with_the_reply_as_evidence(
    session: Session, make_user
):
    """A colleague wrote the address down, and the artefact is a message we
    hold, hashed, under §9.7's retention and citable by the same URN the
    warrant fact cites — which is what `email_candidate`'s CHECK requires of a
    `confirmed` row."""
    ctx, _, _ = _reply_ctx(
        session,
        make_user,
        "Please contact Ananya (ananya@acme.invalid) — she runs platform.",
    )
    label = classify_mod.Label(klass="referral", confidence=0.9, classifier="t", why="")
    chained = referral_mod.chain(session, ctx=ctx, label=label)
    session.commit()
    assert chained.address_recorded is True
    row = (
        session.execute(
            text(
                "SELECT address, status, found_via, evidence_url FROM email_candidate "
                " WHERE person_id = CAST(:p AS uuid)"
            ),
            {"p": chained.person_id},
        )
        .mappings()
        .one()
    )
    assert row["address"] == "ananya@acme.invalid"
    assert row["status"] == "confirmed"
    assert row["found_via"] == "referral"
    assert row["evidence_url"] == f"margin:message:{ctx['message_id']}"


def test_with_no_address_the_waterfall_is_enqueued_for_the_referred_person(
    session: Session, make_user
):
    """A referred founder is the highest-value address in the queue, and
    waiting for a corpus-wide pass would bury it."""
    ctx, _, _ = _reply_ctx(session, make_user, REFERRAL)
    label = classify_mod.Label(klass="referral", confidence=0.9, classifier="t", why="")
    chained = referral_mod.chain(session, ctx=ctx, label=label)
    session.commit()
    assert chained.address_recorded is False
    kinds = {
        r[0]
        for r in session.execute(
            text("SELECT kind FROM work_item WHERE subject_id = CAST(:p AS uuid)"),
            {"p": chained.person_id},
        ).all()
    }
    assert kinds == {"generate", "enrich"}


def test_chaining_the_same_referral_twice_writes_one_draft(session: Session, make_user):
    """The poll re-delivers. `fact_id` is content-addressed, so the second run
    re-asserts the same fact and the `generate` dedupe key is the same."""
    ctx, _, _ = _reply_ctx(session, make_user, REFERRAL)
    label = classify_mod.Label(klass="referral", confidence=0.9, classifier="t", why="")
    first = referral_mod.chain(session, ctx=ctx, label=label)
    session.commit()
    second = referral_mod.chain(session, ctx=ctx, label=label)
    session.commit()
    assert second.fact_id == first.fact_id
    assert second.person_created is False
    assert second.person_id == first.person_id
    assert second.work_id is None  # the dedupe key already existed
    assert (
        session.execute(
            text("SELECT count(*) FROM work_item WHERE kind = 'generate'")
        ).scalar()
        == 1
    )


def test_a_referral_with_no_extractable_name_refuses_without_failing(
    session: Session, make_user
):
    """A referral we cannot act on is still a reply. Failing the work item
    would retry the same unparseable sentence five times and leave a `failed`
    row that reads like a bug."""
    ctx, _, _ = _reply_ctx(session, make_user, "You should talk to someone in platform.")
    label = classify_mod.Label(klass="referral", confidence=0.8, classifier="t", why="")
    chained = referral_mod.chain(session, ctx=ctx, label=label)
    session.commit()
    assert chained.person_id is None
    assert chained.refused == "no name passed `extract`'s three tests"
    assert session.execute(text("SELECT count(*) FROM work_item")).scalar() == 0


def test_a_second_referrer_of_the_same_person_is_a_second_warrant(
    session: Session, make_user
):
    """§11.4: two people may refer the same person, and the second is
    corroboration rather than a contradiction. It is a new warrant and
    deserves its own draft — which is why the dedupe key is the fact and not
    the person."""
    ctx, world, _ = _reply_ctx(session, make_user, REFERRAL)
    label = classify_mod.Label(klass="referral", confidence=0.9, classifier="t", why="")
    first = referral_mod.chain(session, ctx=ctx, label=label)
    session.commit()

    # A second letter, to a second founder at the same company, referring the
    # same person.
    second_person = str(
        session.execute(
            text(
                "INSERT INTO entity (kind, canonical_name) VALUES ('person','Nikhil Shah') "
                "RETURNING entity_id"
            )
        ).scalar_one()
    )
    second_id = str(
        session.execute(
            text(
                "INSERT INTO person (entity_id, name, public_role) "
                "VALUES (CAST(:e AS uuid), 'Nikhil Shah', 'cofounder') RETURNING person_id"
            ),
            {"e": second_person},
        ).scalar_one()
    )
    session.execute(
        text(
            "INSERT INTO affiliation (person_id, company_id, role, valid_from) "
            "VALUES (CAST(:p AS uuid), CAST(:c AS uuid), 'cofounder', CURRENT_DATE)"
        ),
        {"p": second_id, "c": world.company_id},
    )
    session.commit()

    profile_id = a_profile(session, ctx["user_id"], version=2)
    from margin.replies import thread as thread_mod

    sent = a_sent_letter(
        session,
        user_id=ctx["user_id"],
        person_id=second_id,
        profile_id=profile_id,
        recipient="nikhil@acme.invalid",
    )
    message = inbound(
        a_reply(body="Talk to Ananya, she runs platform.", in_reply_to=sent["rfc_message_id"]),
        provider_msg_id="p2",
    )
    found = thread_mod.match(session, message)
    assert found is not None
    message_id = thread_mod.store(session, message, found)
    session.commit()
    ctx2 = {
        **(thread_mod.read(session, str(message_id)) or {}),
        "outbox_id": sent["outbox_id"],
        "recipient": sent["recipient"],
        "user_name": None,
        "trace_id": None,
        "raw": b"",
    }
    second = referral_mod.chain(session, ctx=ctx2, label=label)
    session.commit()

    assert second.person_id == first.person_id  # same person, found not created
    assert second.person_created is False
    assert second.fact_id != first.fact_id  # a different warrant
    assert second.work_id is not None  # and its own draft
    assert (
        session.execute(
            text(
                "SELECT count(*) FROM fact WHERE predicate = 'was_referred_by' "
                "  AND retracted_at IS NULL"
            )
        ).scalar()
        == 2
    )


def test_the_referred_person_gets_blocking_keys(session: Session, make_user):
    """A referred person with no blocking keys is invisible to §7.5's
    resolution — resolvable by nothing, forever — which is worse than the
    duplicate G7 accepts."""
    ctx, _, _ = _reply_ctx(session, make_user, REFERRAL)
    label = classify_mod.Label(klass="referral", confidence=0.9, classifier="t", why="")
    chained = referral_mod.chain(session, ctx=ctx, label=label)
    session.commit()
    entity_id = session.execute(
        text("SELECT entity_id FROM person WHERE person_id = CAST(:p AS uuid)"),
        {"p": chained.person_id},
    ).scalar()
    keys = {
        r[0]
        for r in session.execute(
            text("SELECT block_key FROM entity_block WHERE entity_id = CAST(:e AS uuid)"),
            {"e": entity_id},
        ).all()
    }
    assert any(k.startswith("ph:") for k in keys)


def test_the_referral_predicate_has_a_survivorship_rule(session: Session):
    """§7.3: a predicate with no rule cannot be resolved later, and
    `facts.Claim` raises on one outside the vocabulary. Both halves."""
    from margin import facts as facts_mod

    assert "was_referred_by" in facts_mod.PREDICATES
    assert "was_referred_by" in facts_mod.MULTI_VALUED
    row = (
        session.execute(
            text(
                "SELECT strategy, tier_order FROM survivorship_rule "
                " WHERE predicate = 'was_referred_by'"
            )
        )
        .mappings()
        .one()
    )
    assert row["strategy"] == "most_recent"
    assert row["tier_order"] is None


def test_first_party_is_deliberately_unmapped_and_therefore_cannot_win(session: Session):
    """A stranger's say-so in an email must never outrank the register on a
    predicate they both touch, and `UNKNOWN_TIER`'s documented failure mode is
    exactly that."""
    from margin import facts as facts_mod

    assert referral_mod.SOURCE_KIND not in facts_mod.SOURCE_TIER
    assert facts_mod.DEFAULT_TIER_ORDER[-1] == facts_mod.UNKNOWN_TIER
