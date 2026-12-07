"""§11.13 — the migration discipline, and the controls the schema carries.

The Appendix B diff itself runs as its own CI step (`margin.schema_summary
--check`), because it needs a database built by `alembic upgrade head` on an
*empty* database and nothing else. What is tested here is everything around it:
that the migrations are frozen, that `downgrade` refuses, that the taxonomy
seed is the taxonomy, and that the two controls the schema enforces by itself
actually fire.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text

from margin import taxonomy

API = Path(__file__).resolve().parents[1]
VERSIONS = API / "migrations" / "versions"


def test_migrations_have_not_been_edited_since_they_were_frozen():
    spec = importlib.util.spec_from_file_location("freeze", API / "tools" / "freeze_migrations.py")
    freeze = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(freeze)
    problems = freeze.problems()
    assert problems == [], "\n".join(problems)


def test_every_migration_refuses_to_downgrade():
    """Forward-only is a property of the code, not a note in a document."""
    for path in sorted(VERSIONS.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        assert "def downgrade()" in source, path.name
        body = source.split("def downgrade()", 1)[1]
        assert "raise" in body.split("\n\n", 1)[0] or "raise" in body[:400], (
            f"{path.name}: downgrade() must raise, not pass"
        )


def test_there_is_exactly_one_head():
    """Two heads mean two people added a migration from the same parent, and
    `alembic upgrade head` becomes ambiguous. Catch it in CI, not on deploy."""
    downs: list[str | None] = []
    revs: list[str] = []
    for path in sorted(VERSIONS.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        for line in source.splitlines():
            if line.startswith("revision: str ="):
                revs.append(line.split("=", 1)[1].strip().strip("'\""))
            elif line.startswith("down_revision:"):
                value = line.split("=", 1)[1].strip()
                downs.append(None if value == "None" else value.strip("'\""))
    heads = set(revs) - {d for d in downs if d}
    assert len(heads) == 1, f"expected one head, found {sorted(heads)}"


# ── the taxonomy (ADR-0001) ─────────────────────────────────────────────


def test_every_seeded_path_is_legal():
    paths = taxonomy.paths()
    assert len(paths) == len(set(paths)), "the taxonomy has a duplicate path"
    assert all(taxonomy.is_legal(p) for p in paths)


def test_the_tree_is_three_levels_and_no_deeper():
    assert max(p.count(".") + 1 for p in taxonomy.paths()) == taxonomy.MAX_DEPTH


def test_labels_match_the_ltree_grammar():
    for path in taxonomy.paths():
        for label in path.split("."):
            assert taxonomy.LABEL.match(label), f"{label!r} in {path!r} is not a legal ltree label"


def test_an_invented_path_is_not_legal():
    assert not taxonomy.is_legal("fintech.lending.msme")
    assert not taxonomy.is_legal("fintech.unknown")
    assert not taxonomy.is_legal("crypto")
    assert not taxonomy.is_legal("fintech.lending.sme.india")


def test_a_partial_path_is_legal_so_abstention_is_possible():
    """ADR-0001: a company we cannot place sits on its deepest confident
    ancestor. `ltree` prefix matching makes that useful rather than wrong."""
    assert taxonomy.is_legal("fintech")
    assert taxonomy.is_legal("fintech.lending")


def test_the_database_seed_is_the_code(session):
    seeded = {
        str(r.path) for r in session.execute(text("SELECT path::text AS path FROM sector_node")).all()
    }
    assert seeded == set(taxonomy.paths()), (
        "migration 0001's seed and margin/taxonomy.py have drifted; a change to "
        "the tree is a new migration plus a rescore (ADR-0001)"
    )


def test_a_company_cannot_carry_a_sector_the_taxonomy_does_not_have(session):
    entity = session.execute(
        text("INSERT INTO entity (kind, canonical_name) VALUES ('company','T') RETURNING entity_id")
    ).scalar_one()
    session.commit()
    with pytest.raises(Exception) as excinfo:
        session.execute(
            text("INSERT INTO company (entity_id, name, sector) VALUES (:e, 'T', 'fintech.lending.msme')"),
            {"e": entity},
        )
        session.commit()
    assert "fk_company_sector" in str(excinfo.value)
    session.rollback()


def test_a_legal_sector_is_accepted_and_prefix_queryable(session):
    entity = session.execute(
        text("INSERT INTO entity (kind, canonical_name) VALUES ('company','T') RETURNING entity_id")
    ).scalar_one()
    session.execute(
        text("INSERT INTO company (entity_id, name, sector) VALUES (:e, 'T', 'fintech.lending.sme')"),
        {"e": entity},
    )
    session.commit()
    hit = session.execute(
        text("SELECT count(*) FROM company WHERE sector <@ 'fintech'::ltree")
    ).scalar_one()
    assert hit == 1, "ltree prefix matching is the reason sector is an ltree at all"


# ── audit_log is append-only (§9.10, Appendix B note 4) ─────────────────


def test_audit_log_refuses_delete(session):
    session.execute(
        text("INSERT INTO audit_log (actor, action, subject) VALUES ('test','send','x')")
    )
    session.commit()
    with pytest.raises(Exception) as excinfo:
        session.execute(text("DELETE FROM audit_log"))
        session.commit()
    assert "append-only" in str(excinfo.value)
    session.rollback()
    assert session.execute(text("SELECT count(*) FROM audit_log")).scalar_one() == 1


def test_audit_log_refuses_to_have_its_action_rewritten(session):
    session.execute(
        text("INSERT INTO audit_log (actor, action, subject) VALUES ('test','send','x')")
    )
    session.commit()
    with pytest.raises(Exception) as excinfo:
        session.execute(text("UPDATE audit_log SET action = 'approve'"))
        session.commit()
    assert "append-only" in str(excinfo.value)
    session.rollback()


def test_audit_log_allows_the_pseudonymisation_section_11_11_requires(session):
    """§11.11 keeps audit rows after `DELETE /me`, reduced to a hashed subject.
    That one change must be possible, or the erasure path cannot complete."""
    user = "11111111-1111-1111-1111-111111111111"
    session.execute(
        text("INSERT INTO audit_log (user_id, actor, action, subject) VALUES (:u,'test','erasure','pat@example.invalid')"),
        {"u": user},
    )
    session.commit()
    session.execute(
        text("UPDATE audit_log SET user_id = NULL, subject = :h"),
        {"h": "sha256:" + "0" * 64},
    )
    session.commit()
    row = session.execute(text("SELECT user_id, subject, action FROM audit_log")).one()
    assert row.user_id is None
    assert row.subject.startswith("sha256:")
    assert row.action == "erasure"


def test_audit_log_only_accepts_the_actions_section_9_10_names(session):
    with pytest.raises(Exception) as excinfo:
        session.execute(
            text("INSERT INTO audit_log (actor, action) VALUES ('test','profile_view')")
        )
        session.commit()
    assert "ck_audit_log_action" in str(excinfo.value)
    session.rollback()


# ── the other schema-level controls ─────────────────────────────────────


def test_suppression_takes_an_address_or_a_domain_but_not_both(session):
    session.execute(
        text("INSERT INTO suppression (address_sha256, reason) VALUES (repeat('a',64),'bounce')")
    )
    session.execute(text("INSERT INTO suppression (domain, reason) VALUES ('example.invalid','complaint')"))
    session.commit()
    with pytest.raises(Exception) as excinfo:
        session.execute(
            text(
                "INSERT INTO suppression (address_sha256, domain, reason) "
                "VALUES (repeat('b',64),'other.invalid','manual')"
            )
        )
        session.commit()
    assert "address_xor_domain" in str(excinfo.value)
    session.rollback()


def test_a_confirmed_address_must_name_its_evidence(session):
    """M2's exit test is tracing one `confirmed` address back to the artefact it
    came from. A confirmation with no URL cannot be traced, so it is refused."""
    entity = session.execute(
        text("INSERT INTO entity (kind, canonical_name) VALUES ('person','P') RETURNING entity_id")
    ).scalar_one()
    person = session.execute(
        text("INSERT INTO person (entity_id, name) VALUES (:e,'P') RETURNING person_id"),
        {"e": entity},
    ).scalar_one()
    session.commit()
    with pytest.raises(Exception) as excinfo:
        session.execute(
            text(
                "INSERT INTO email_candidate (person_id, address, address_sha256, status, "
                "confidence, found_via) VALUES (:p,'p@example.invalid',repeat('a',64),"
                "'confirmed',0.9,'careers')"
            ),
            {"p": person},
        )
        session.commit()
    assert "confirmed_needs_evidence" in str(excinfo.value)
    session.rollback()


def test_a_mailbox_token_and_its_nonce_are_present_together_or_not_at_all(session, make_user):
    user = make_user("mailbox@example.invalid")
    with pytest.raises(Exception) as excinfo:
        session.execute(
            text(
                "INSERT INTO mailbox (user_id, provider, address, refresh_token) "
                "VALUES (:u,'gmail','a@example.invalid','\\x00'::bytea)"
            ),
            {"u": user},
        )
        session.commit()
    assert "token_nonce_paired" in str(excinfo.value)
    session.rollback()


def test_a_binding_cannot_point_at_a_sentence_that_does_not_exist(session, make_user):
    """§11.14: a performance optimisation that drops bindings is a product
    regression. The composite foreign key is what makes that structural."""
    user = make_user("binding@example.invalid")
    entity = session.execute(
        text("INSERT INTO entity (kind, canonical_name) VALUES ('person','P') RETURNING entity_id")
    ).scalar_one()
    person = session.execute(
        text("INSERT INTO person (entity_id, name) VALUES (:e,'P') RETURNING person_id"),
        {"e": entity},
    ).scalar_one()
    profile = session.execute(
        text("INSERT INTO profile (user_id) VALUES (:u) RETURNING profile_id"), {"u": user}
    ).scalar_one()
    draft = session.execute(
        text(
            "INSERT INTO draft (user_id, person_id, profile_id, model) "
            "VALUES (:u,:p,:pr,'test') RETURNING draft_id"
        ),
        {"u": user, "p": person, "pr": profile},
    ).scalar_one()
    source = session.execute(
        text(
            "INSERT INTO source (kind, url, robots_ok, evidence_hash) "
            "VALUES ('careers','https://example.invalid',true,repeat('a',64)) RETURNING source_id"
        )
    ).scalar_one()
    session.execute(
        text(
            "INSERT INTO fact (fact_id, subject_id, predicate, object_json, valid_from, "
            "source_id, extractor, confidence, evidence_span, evidence_hash) VALUES "
            "(repeat('f',64), :e, 'employs', '{}'::jsonb, current_date, :s, 'test-v1', 0.9, "
            "'span', repeat('a',64))"
        ),
        {"e": entity, "s": source},
    )
    session.commit()

    with pytest.raises(Exception) as excinfo:
        session.execute(
            text(
                "INSERT INTO draft_binding (draft_id, ordinal, fact_id, span_start, span_end) "
                "VALUES (:d, 0, repeat('f',64), 0, 5)"
            ),
            {"d": draft},
        )
        session.commit()
    assert "fk_draft_binding_sentence" in str(excinfo.value)
    session.rollback()
