"""§9.3's dashboard: six numbers, and the two that are not states.

The count is the test. §9.3's own sentence is "resisting the urge to build
twenty panels", and the only thing that resists it a year from now is a
failure. The rest of this file is about the three numbers whose arithmetic can
be wrong without anything raising:

- **freshness is `None` on an empty corpus**, not zero. A p50 of zero reads as
  "the newest fact arrived this second", which is the opposite of what an empty
  `fact` table means.
- **the gate trend excludes abstentions from the rate** and reports them. A
  gate that stopped running must not look like a gate that stopped rejecting.
- **`suppressed` comes from `audit_log`, not from an outbox state.** A send the
  guard refused never became an outbox row, and on this deployment that is the
  largest of the three outcomes by design (§0.4).
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.ops import dashboard
from tests.sending import a_draft, a_profile, connect_mailbox
from tests.world import build_world


def test_the_dashboard_is_six_numbers(session: Session):
    assert len(dashboard.NUMBERS) == 6
    assert tuple(dashboard.snapshot(session)) == dashboard.NUMBERS


def test_the_six_are_section_9_3s_six_in_the_documents_order(session: Session):
    assert dashboard.NUMBERS == (
        "queue_depth",
        "freshness",
        "gate_rejection",
        "quota_remaining",
        "send_outcomes",
        "uncertain_outbox",
    )


def test_an_empty_corpus_has_no_freshness_rather_than_perfect_freshness(session: Session):
    out = dashboard.freshness(session)
    assert out["p50_age_seconds"] is None
    assert out["sources"] == 0
    assert out["by_kind"] == {}


def test_freshness_is_per_source_kind_and_each_kind_keeps_its_own_age(session: Session):
    """The near-defect this guards: the first draft read ages and timestamps in
    two `GROUP BY` queries and zipped them, which would have labelled a source
    with another source's age. `build_world` writes facts from two source kinds,
    so a crossed pair is detectable."""
    build_world(session)
    out = dashboard.freshness(session)
    assert out["sources"] == len(out["by_kind"]) >= 2
    for kind, row in out["by_kind"].items():
        assert row["facts"] > 0, kind
        assert row["age_seconds"] is not None and row["age_seconds"] >= 0
        assert row["newest"] is not None
    assert out["p50_age_seconds"] is not None


def test_a_retracted_fact_does_not_keep_a_source_looking_fresh(session: Session):
    world = build_world(session)
    before = dashboard.freshness(session)
    session.execute(
        text("UPDATE fact SET retracted_at = now() WHERE source_id = CAST(:s AS uuid)"),
        {"s": world.source_id},
    )
    after = dashboard.freshness(session)
    assert sum(r["facts"] for r in after["by_kind"].values()) < sum(
        r["facts"] for r in before["by_kind"].values()
    )


def _gate(session: Session, draft_id: str, gate: str, outcome: str) -> None:
    session.execute(
        text(
            "INSERT INTO gate_result (draft_id, gate, outcome, duration_ms) "
            "VALUES (CAST(:d AS uuid), :g, :o, 1)"
        ),
        {"d": draft_id, "g": gate, "o": outcome},
    )


def test_the_gate_trend_is_two_windows_and_their_difference(session: Session, make_user):
    user_id = make_user()
    world = build_world(session)
    profile_id = a_profile(session, user_id)

    # Last week: one rejection in two. This week: none in two.
    old = a_draft(
        session, user_id=user_id, person_id=world.person_id, profile_id=profile_id
    )
    session.execute(
        text(
            "UPDATE draft SET created_at = now() - interval '9 days' "
            " WHERE draft_id = CAST(:d AS uuid)"
        ),
        {"d": old},
    )
    _gate(session, old, "g6_entailment", "reject")
    new_a = a_draft(
        session, user_id=user_id, person_id=world.person_id, profile_id=profile_id
    )
    _gate(session, new_a, "g6_entailment", "pass")

    by_gate = dashboard.gate_rejection(session)["by_gate"]
    assert by_gate["g6_entailment"]["previous"]["rate"] == 1.0
    assert by_gate["g6_entailment"]["current"]["rate"] == 0.0
    assert by_gate["g6_entailment"]["delta"] == -1.0


def test_an_abstention_is_reported_and_left_out_of_the_rate(session: Session, make_user):
    user_id = make_user()
    world = build_world(session)
    profile_id = a_profile(session, user_id)
    draft_id = a_draft(
        session, user_id=user_id, person_id=world.person_id, profile_id=profile_id
    )
    _gate(session, draft_id, "g8_claim", "abstain")

    slot = dashboard.gate_rejection(session)["by_gate"]["g8_claim"]["current"]
    assert slot == {"total": 1, "rejected": 0, "abstained": 1, "rate": None}


def test_a_suppressed_send_is_counted_from_the_audit_log(session: Session):
    """§9.3 number 5's third word is not an outbox state."""
    session.execute(
        text(
            "INSERT INTO audit_log (user_id, actor, action, subject) "
            "VALUES (NULL, 'system', 'send_blocked', 'sha256:deadbeef')"
        )
    )
    out = dashboard.send_outcomes(session)
    assert out["suppressed"] == 1
    assert out["sent"] == 0 and out["bounced"] == 0
    assert out["window_days"] == dashboard.WINDOW_DAYS


def test_an_uncertain_row_is_reported_as_somebodys_task(session: Session, make_user):
    user_id = make_user()
    world = build_world(session)
    profile_id = a_profile(session, user_id)
    draft_id = a_draft(
        session, user_id=user_id, person_id=world.person_id, profile_id=profile_id
    )
    mailbox_id = connect_mailbox(session, user_id)
    session.execute(
        text(
            "INSERT INTO outbox (user_id, mailbox_id, idempotency_key, draft_id, "
            "                    recipient, state, unsubscribe_token) "
            "VALUES (CAST(:u AS uuid), CAST(:m AS uuid), 'k1', CAST(:d AS uuid), "
            "        'founder@example.invalid', 'uncertain', 't1')"
        ),
        {"u": user_id, "m": mailbox_id, "d": draft_id},
    )

    body = dashboard.snapshot(session)
    assert body["uncertain_outbox"]["count"] == 1
    assert body["uncertain_outbox"]["must_be_zero"] is True
    assert body["uncertain_outbox"]["human_task"] is True
    assert body["uncertain_outbox"]["oldest"] is not None
