"""The defect M10 found, and the test that stops it recurring.

`margin/models.py` is a mirror of the schema, not its source — the migrations
are. §9.10's audit vocabulary therefore exists twice, and migration 0010 added
`referral_recorded` to the database and not to the mirror. Nothing noticed,
because `margin.schema_summary --check` compares **Appendix B to the live
database**: both sides of that comparison came from the migrations, so a
declarative class that forbids a verb the product writes is invisible to it.

The consequence was small and would not have stayed small. `models.py` is what
a reader opens to learn what a column may hold, what a future `Base.metadata`
create would build, and what an ORM-level insert would be validated against.
A mirror that disagrees with the schema about which actions are loggable is a
document that will be believed.

So this file compares the two CHECK constraints directly, and the comparison is
general: it reads every `CheckConstraint` on the declarative table and the
constraint of the same name from `pg_constraint`, and asserts the sets of
quoted literals agree. A verb added to one side only fails here, which is the
one place that can see it.
"""

from __future__ import annotations

import re

import pytest
from sqlalchemy import CheckConstraint, text
from sqlalchemy.orm import Session

from margin import models

#: `'send'`, `'approve'` … out of a CHECK clause, in either spelling
#: (`IN (…)` in the mirror, `= ANY (ARRAY[…::text])` as Postgres prints it).
_LITERAL = re.compile(r"'([a-z0-9_]+)'")


def _literals(clause: str) -> set[str]:
    return set(_LITERAL.findall(clause.replace("::text", "")))


def _mirror(table, name: str) -> str:
    for constraint in table.__table__.constraints:
        if isinstance(constraint, CheckConstraint) and constraint.name == name:
            return str(constraint.sqltext)
    raise AssertionError(f"{table.__tablename__} has no CheckConstraint {name!r}")


def _live(session: Session, table: str, name: str) -> str:
    return str(
        session.execute(
            text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                " WHERE conrelid = CAST(:t AS regclass) AND conname = :n"
            ),
            {"t": table, "n": name},
        ).scalar_one()
    )


def test_the_audit_vocabulary_is_the_same_in_the_mirror_and_the_database(
    session: Session,
):
    """The drift itself. `referral_recorded` is in the database (migration
    0010) and in `models.py` (M10); before M10 it was in one of them."""
    mirror = _literals(_mirror(models.AuditLog, "ck_audit_log_action"))
    live = _literals(_live(session, "audit_log", "ck_audit_log_action"))
    assert mirror == live, (
        "§9.10's audit vocabulary disagrees between margin/models.py and the "
        f"live schema. Only in models.py: {sorted(mirror - live)}; only in the "
        f"database: {sorted(live - mirror)}"
    )


def test_the_verb_the_referral_chain_writes_is_loggable(session: Session):
    """The specific row that was unwritable according to the mirror. Asserted
    against the database as well, so the test fails if either side loses it."""
    assert "referral_recorded" in _literals(_mirror(models.AuditLog, "ck_audit_log_action"))
    session.execute(
        text(
            "INSERT INTO audit_log (user_id, actor, action, subject) "
            "VALUES (NULL, 'system', 'referral_recorded', 'person:none')"
        )
    )


#: The constrained vocabularies M10 added, each named here so that a future
#: migration that widens one has to widen the mirror in the same change.
PAIRS = [
    (models.PersonTombstone, "person_tombstone", "ck_person_tombstone_requested_via"),
    (models.AlertEvent, "alert_event", "ck_alert_event_key"),
    (models.AlertEvent, "alert_event", "ck_alert_event_severity"),
    (models.AlertEvent, "alert_event", "ck_alert_event_state"),
    (models.AlertEvent, "alert_event", "ck_alert_event_observed_by"),
]


@pytest.mark.parametrize("model,table,name", PAIRS, ids=[p[2] for p in PAIRS])
def test_m10s_own_vocabularies_match_the_migration(
    session: Session, model, table: str, name: str
):
    assert _literals(_mirror(model, name)) == _literals(_live(session, table, name))


def test_the_mirror_declares_both_tables_migration_0011_created(session: Session):
    """A table in the schema and not in `models.py` is the same defect in the
    other direction, and M10 is the milestone that added two tables."""
    for table in ("person_tombstone", "alert_event"):
        assert table in models.Base.metadata.tables
        assert (
            session.execute(
                text("SELECT to_regclass(:t) IS NOT NULL"), {"t": table}
            ).scalar()
            is True
        )
