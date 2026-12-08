"""The warranted draft — the last clause of §10.2's M9 exit test.

> a reply ingested, classified, and a **referral chained into a new warranted
> draft**

The draft is where the chain has to survive contact with §7.9's gate stack,
and the question it turns on is ② — docs/06's Don't-Send gate. A referred
person is, almost by definition, somebody the corpus knows little about: they
were named in an email, not found by a crawl. So the ordinary path refuses
them, and `evidence.WARRANT_RELEVANCE` is the argument for why it should not.

This file pins down all four halves of that argument:

1. a warrant is `strong`, and it does not have to clear the specificity median
2. a warrant satisfies ② **on its own**, so a referred person with one public
   fact gets a letter
3. without the warrant the *same* person is refused — which is what makes (2)
   a decision rather than a loosening
4. `never_mention` still outranks the warrant, because a letter the sender
   would not have written is not improved by being warranted
"""

from __future__ import annotations

import json

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.generate import evidence as evidence_mod
from margin.handlers import generation
from margin.replies import classify as classify_mod
from margin.replies import referral as referral_mod
from tests.replies import a_reply, a_sent_letter, inbound
from tests.sending import a_profile
from tests.world import build_world

REFERRAL = "I'm not the right person — talk to Ananya, she runs platform."


def _chain(session: Session, make_user):
    """A referral, chained — so there is a warrant fact and a `generate` row."""
    from margin.replies import thread as thread_mod

    user_id = make_user()
    world = build_world(session)
    profile_id = a_profile(session, user_id)
    sent = a_sent_letter(
        session, user_id=user_id, person_id=world.person_id, profile_id=profile_id
    )
    message = inbound(a_reply(body=REFERRAL, in_reply_to=sent["rfc_message_id"]))
    found = thread_mod.match(session, message)
    assert found is not None
    message_id = thread_mod.store(session, message, found)
    session.commit()
    ctx = {
        **(thread_mod.read(session, str(message_id)) or {}),
        "outbox_id": sent["outbox_id"],
        "recipient": sent["recipient"],
        "user_name": None,
        "trace_id": None,
        "raw": b"",
    }
    chained = referral_mod.chain(
        session,
        ctx=ctx,
        label=classify_mod.Label(klass="referral", confidence=0.9, classifier="t", why=""),
    )
    session.commit()
    assert chained.fact_id is not None
    return user_id, world, chained


def _lease(chained, *, user_id: str):
    from margin.work import Lease

    return Lease(
        work_id=2,
        kind="generate",
        subject_id=chained.person_id,
        user_id=user_id,
        priority=3,
        payload={
            "person_id": chained.person_id,
            "warrant_fact_id": chained.fact_id,
            "warrant": "referral",
        },
        attempts=1,
    )


# ── 1 and 2: what a warrant does ────────────────────────────────────────


def test_a_warrant_is_strong_and_satisfies_gate_two_on_its_own(session: Session, make_user):
    """A referral is not a guess: a person who knows the recipient has said in
    writing that this contact should happen. Running that through the ranker
    would score it by how well a reason sentence could be written about it,
    which is the wrong question asked of the one fact in the ledger authored by
    a human about this specific pairing."""
    _, _, chained = _chain(session, make_user)
    facts = [
        dict(r)
        for r in session.execute(
            text(
                "SELECT f.fact_id, f.predicate, f.object_json, f.valid_from, f.valid_to, "
                "       f.retracted_at, f.evidence_span, s.kind AS source_kind, s.url AS source_url "
                "  FROM fact f JOIN source s ON s.source_id = f.source_id "
                " WHERE f.fact_id = :f"
            ),
            {"f": chained.fact_id},
        ).mappings()
    ]
    # One fact, no ranking reasons at all — the hardest case for ②.
    selection = evidence_mod.select(
        session, facts=facts, reasons=(), warrant_fact_ids=(chained.fact_id,)
    )
    assert selection.sendable is True
    assert selection.warranted is True
    assert selection.refusal is None
    chosen = selection.chosen[0]
    assert chosen.fact_id == chained.fact_id
    assert chosen.strong is True
    assert chosen.relevance == evidence_mod.WARRANT_RELEVANCE


def test_the_same_fact_without_the_warrant_is_refused(session: Session, make_user):
    """What makes the exemption a decision rather than a loosening: one fact
    and no reason is a Don't-Send refusal, exactly as it was before M9."""
    _, _, chained = _chain(session, make_user)
    facts = [
        dict(r)
        for r in session.execute(
            text(
                "SELECT f.fact_id, f.predicate, f.object_json, f.valid_from, f.valid_to, "
                "       f.retracted_at, f.evidence_span, s.kind AS source_kind, s.url AS source_url "
                "  FROM fact f JOIN source s ON s.source_id = f.source_id "
                " WHERE f.fact_id = :f"
            ),
            {"f": chained.fact_id},
        ).mappings()
    ]
    selection = evidence_mod.select(session, facts=facts, reasons=())
    assert selection.sendable is False
    assert selection.warranted is False
    assert "Nothing here is worth a letter yet" in (selection.refusal or "")


def test_never_mention_outranks_the_warrant(session: Session, make_user):
    """A letter the sender would not have written is not improved by being
    warranted. docs/06 calls the blocklist "a hard blocklist checked in gate 1,
    not a prompt suggestion", and applying it at selection means the forbidden
    fact is never in the prompt at all."""
    _, _, chained = _chain(session, make_user)
    facts = [
        dict(r)
        for r in session.execute(
            text(
                "SELECT f.fact_id, f.predicate, f.object_json, f.valid_from, f.valid_to, "
                "       f.retracted_at, f.evidence_span, s.kind AS source_kind, s.url AS source_url "
                "  FROM fact f JOIN source s ON s.source_id = f.source_id "
                " WHERE f.fact_id = :f"
            ),
            {"f": chained.fact_id},
        ).mappings()
    ]
    selection = evidence_mod.select(
        session,
        facts=facts,
        reasons=(),
        warrant_fact_ids=(chained.fact_id,),
        never_mention=("Ananya",),
    )
    assert selection.sendable is False
    assert selection.warranted is False
    dropped = [c for c in selection.considered if c.dropped_for]
    assert dropped and dropped[0].dropped_for.startswith("never_mention:")


# ── 3: the whole chain, through the real generate stage ─────────────────


def test_the_queued_generate_item_produces_a_draft_for_the_referred_person(
    session: Session, make_user
):
    """End to end: the reply's `generate` row, run by the real handler, writes
    a draft bound to the referral — and says in its summary that ② was
    satisfied by the warrant rather than by the fact count."""
    user_id, _, chained = _chain(session, make_user)
    result = generation.generate(session, _lease(chained, user_id=user_id))
    session.commit()

    assert result["generated"] == 1, result
    assert result["warrant"]["fact_ids"] == [chained.fact_id]
    assert result["warrant"]["kind"] == "referral"
    assert result["warrant"]["satisfied_gate_2"] is True

    draft = (
        session.execute(
            text(
                "SELECT person_id, state, evidence FROM draft WHERE draft_id = CAST(:d AS uuid)"
            ),
            {"d": result["draft_id"]},
        )
        .mappings()
        .one()
    )
    assert str(draft["person_id"]) == chained.person_id
    assert draft["evidence"]["warranted"] is True

    # The sentence is bound to the referral, which is what makes "the warrant
    # is the referral" a statement about the ledger rather than about prose.
    bound = {
        r[0]
        for r in session.execute(
            text("SELECT fact_id FROM draft_binding WHERE draft_id = CAST(:d AS uuid)"),
            {"d": result["draft_id"]},
        ).all()
    }
    assert chained.fact_id in bound


def test_a_draft_for_a_referred_person_is_not_queued_to_send(
    session: Session, make_user
):
    """`REFERRAL_AUTOSEND` is false: the chain ends at a draft in review.
    §6's whole review interface exists because a letter is sent by a person,
    and the name this one is addressed to was typed by somebody else."""
    from margin.config import settings

    user_id, _, chained = _chain(session, make_user)
    result = generation.generate(session, _lease(chained, user_id=user_id))
    session.commit()
    assert settings().referral_autosend is False
    assert (
        session.execute(
            text("SELECT count(*) FROM outbox WHERE draft_id = CAST(:d AS uuid)"),
            {"d": result["draft_id"]},
        ).scalar()
        == 0
    )
    assert session.execute(text("SELECT count(*) FROM work_item WHERE kind='send'")).scalar() == 0


def test_an_ordinary_generate_item_is_unchanged_by_m9(session: Session, make_user):
    """The warrant is absent on every other `generate` item, and its absence
    must change nothing: `warrant_fact_ids` is empty, ② is the strong-fact
    count again, and the summary carries no `warrant` key at all."""
    from margin.work import Lease

    user_id = make_user()
    world = build_world(session)
    a_profile(session, user_id)
    result = generation.generate(
        session,
        Lease(
            work_id=3,
            kind="generate",
            subject_id=world.person_id,
            user_id=user_id,
            priority=3,
            payload={},
            attempts=1,
        ),
    )
    session.commit()
    assert "warrant" not in result
    assert result["generated"] == 1, result
