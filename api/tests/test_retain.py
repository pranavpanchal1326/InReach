"""§9.11 — retention as a job, and §9.10's audit trail of it."""

from __future__ import annotations

import re
from pathlib import Path

from sqlalchemy import text

from margin.handlers.retain import RULES, handle
from margin.work import Lease

BLUEPRINT = Path(__file__).resolve().parents[2] / "BLUEPRINT.md"


def _lease() -> Lease:
    return Lease(
        work_id=1, kind="retain", subject_id=None, user_id=None, priority=5, payload={}, attempts=1
    )


def test_every_row_of_section_9_7_has_a_rule():
    """§9.11: the job "enforces every row of §9.7's table".

    This reads the blueprint rather than restating it, so adding a retention
    duration to the document without implementing it fails the build — which is
    the whole difference between a policy and a job.
    """
    doc = BLUEPRINT.read_text(encoding="utf-8")
    block = doc.split("### 9.7 Retention", 1)[1].split("```", 2)[1]
    subjects = [
        line.split()[0].rstrip(",")
        for line in block.strip().splitlines()
        if line.strip() and not line.startswith("#")
    ]
    assert subjects, "could not read §9.7's retention table"

    implemented = {r.name for r in RULES}
    # §9.7 names subjects in prose ("drafts, sent"); the rules name them in
    # schema terms. The mapping is explicit so neither side can drift silently.
    mapping = {
        "raw": "raw_document",
        "facts": "fact",
        "drafts": None,  # covered by draft_sent and draft_rejected
        "events": "outreach_event",
        "suppression": "suppression",
        "er_decision": "er_decision",
    }
    for subject in subjects:
        target = mapping.get(subject, subject)
        if target is None:
            assert {"draft_sent", "draft_rejected"} <= implemented
            continue
        assert target in implemented, f"§9.7 lists {subject!r} and no rule enforces it"


def test_permanent_rules_state_a_reason():
    for rule in RULES:
        if rule.days is None:
            assert rule.reason, f"{rule.name} is permanent with no reason given"
            assert not rule.sql
        else:
            assert rule.sql, f"{rule.name} has a window and no statement"


def test_raw_documents_older_than_thirty_days_are_deleted(session):
    source = session.execute(
        text(
            "INSERT INTO source (kind, url, robots_ok, evidence_hash) "
            "VALUES ('careers', 'https://example.invalid', true, repeat('a', 64)) "
            "RETURNING source_id"
        )
    ).scalar_one()
    session.execute(
        text(
            "INSERT INTO raw_document (source_id, body, fetched_at) VALUES "
            "(:s, 'stale', now() - interval '31 days'), (:s, 'fresh', now())"
        ),
        {"s": source},
    )
    session.commit()

    result = handle(session, _lease())
    session.commit()

    assert result["deleted"]["raw_document"] == 1
    bodies = [r.body for r in session.execute(text("SELECT body FROM raw_document")).all()]
    assert bodies == ["fresh"]
    # The evidence_hash on `source` outlives the bytes, which is why dropping
    # the document loses no provenance (§9.7).
    assert session.execute(text("SELECT count(*) FROM source")).scalar_one() == 1


def test_deletions_are_written_to_the_audit_log(session):
    source = session.execute(
        text(
            "INSERT INTO source (kind, url, robots_ok, evidence_hash) "
            "VALUES ('rss', 'https://example.invalid/f', true, repeat('b', 64)) RETURNING source_id"
        )
    ).scalar_one()
    session.execute(
        text(
            "INSERT INTO raw_document (source_id, body, fetched_at) "
            "VALUES (:s, 'stale', now() - interval '90 days')"
        ),
        {"s": source},
    )
    session.commit()

    handle(session, _lease())
    session.commit()

    rows = session.execute(
        text("SELECT action, subject FROM audit_log WHERE action = 'retention_delete'")
    ).all()
    assert len(rows) == 1
    assert re.fullmatch(r"raw_document:1:30d", rows[0].subject), rows[0].subject


def test_nothing_deleted_means_nothing_logged(session):
    handle(session, _lease())
    session.commit()
    assert session.execute(text("SELECT count(*) FROM audit_log")).scalar_one() == 0


def test_the_job_is_idempotent(session):
    source = session.execute(
        text(
            "INSERT INTO source (kind, url, robots_ok, evidence_hash) "
            "VALUES ('rss', 'https://example.invalid/g', true, repeat('c', 64)) RETURNING source_id"
        )
    ).scalar_one()
    session.execute(
        text(
            "INSERT INTO raw_document (source_id, body, fetched_at) "
            "VALUES (:s, 'stale', now() - interval '45 days')"
        ),
        {"s": source},
    )
    session.commit()

    first = handle(session, _lease())
    session.commit()
    second = handle(session, _lease())
    session.commit()

    assert first["deleted"]["raw_document"] == 1
    assert second["deleted"]["raw_document"] == 0
    assert session.execute(text("SELECT count(*) FROM audit_log")).scalar_one() == 1


def test_finished_work_items_are_pruned_but_failures_are_kept(session):
    session.execute(
        text(
            "INSERT INTO work_item (kind, state, finished_at) VALUES "
            "('retain', 'done',   now() - interval '8 days'), "
            "('retain', 'done',   now()), "
            "('retain', 'failed', now() - interval '8 days')"
        )
    )
    session.commit()

    result = handle(session, _lease())
    session.commit()

    assert result["deleted"]["work_item_done"] == 1
    states = sorted(r.state for r in session.execute(text("SELECT state FROM work_item")).all())
    assert states == ["done", "failed"], "the queue's error log must survive the sweep"
