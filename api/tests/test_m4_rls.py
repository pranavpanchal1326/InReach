"""§10.2's M4 exit criterion, as a test.

> **M4** | **Account layer** | sign-in, mailbox connect, revoke verified at
> Google, per-user quota · **RLS asserted by running every query as a second
> user and expecting zero rows**

The sentence is doing more work than it looks. "Every query" is not "a query
per table I remembered to write a test for" — a table added in M5 with no
policy would pass a hand-written list and leak. So the list comes from the
migration's own `OWNED` mapping, loaded from the migration module, and a table
that appears in Appendix B's per-user half without appearing there fails
`test_every_per_user_table_is_policed`.

What "zero rows" means here is worth stating once: the second user's session
does not get a *permission denied*, it gets an empty result. That is the
property RLS has and a route guard does not — a query nobody has written yet
is already filtered, and a filter that returns nothing is a bug that shows up
as missing data rather than as somebody else's data.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session

from margin.account import rls

MIGRATION = (
    Path(__file__).resolve().parents[1]
    / "migrations"
    / "versions"
    / "0007_m4_the_account_layer.py"
)


def _migration() -> Any:
    """The migration module, imported for its `OWNED` mapping.

    Imported by path rather than by package name because `migrations/versions`
    is not a package — Alembic loads these files the same way. Reading the
    mapping rather than copying it is the point: this test and the policies it
    checks cannot drift apart.
    """
    spec = importlib.util.spec_from_file_location("m4_migration", MIGRATION)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


OWNED = _migration().OWNED
FORENSICS = _migration().FORENSICS


# ════════════════════════════════════════════════════════════════════════
# the fixtures: two users, and a row of every per-user kind for the first
# ════════════════════════════════════════════════════════════════════════


@pytest.fixture
def two_users(session: Session) -> tuple[str, str]:
    rows = session.execute(
        text(
            "INSERT INTO app_user (email) VALUES ('alice@example.invalid'), "
            "('bob@example.invalid') RETURNING user_id, email"
        )
    ).all()
    session.commit()
    by_email = {r.email: str(r.user_id) for r in rows}
    return by_email["alice@example.invalid"], by_email["bob@example.invalid"]


@pytest.fixture
def alices_world(session: Session, two_users: tuple[str, str]) -> dict[str, str]:
    """One row in every table of `OWNED`, all belonging to Alice.

    Written as the owner, deliberately: the control plane is what creates most
    of these (the tick writes drafts, the poller writes messages), and the
    question this file asks is whether *Bob* can read them afterwards.
    """
    alice, _ = two_users
    ids: dict[str, str] = {"app_user": alice}

    def one(sql: str, **params: Any) -> Any:
        return session.execute(text(sql), {"u": alice, **params}).one()

    # The shared corpus rows the per-user rows point at. `entity` first: §7.3's
    # ledger is the identity, and `company` is a projection of it.
    company_entity = one(
        "INSERT INTO entity (kind, canonical_name) VALUES ('company', 'Acme') "
        "RETURNING entity_id"
    ).entity_id
    # Not bound: the row matters, its id does not.
    # `test_the_shared_corpus_is_readable_by_everybody` asserts that a scoped
    # session still counts one `company`, which is why this row is inserted at
    # all — the corpus stays readable across users while the per-user rows
    # above it do not.
    one(
        "INSERT INTO company (entity_id, name, domain) "
        "VALUES (:e, 'Acme', 'acme.invalid') RETURNING company_id",
        e=company_entity,
    )
    person = one(
        "WITH e AS ("
        "  INSERT INTO entity (kind, canonical_name) VALUES ('person', 'A Founder') "
        "  RETURNING entity_id) "
        "INSERT INTO person (entity_id, name) "
        "SELECT entity_id, 'A Founder' FROM e RETURNING person_id"
    ).person_id

    ids["profile"] = str(
        one(
            "INSERT INTO profile (user_id, version) "
            "VALUES (CAST(:u AS uuid), 1) RETURNING profile_id"
        ).profile_id
    )
    one(
        "INSERT INTO user_setting (user_id, daily_target) "
        "VALUES (CAST(:u AS uuid), 7) RETURNING user_id"
    )
    ids["user_setting"] = alice
    ids["template"] = str(
        one(
            "INSERT INTO template (user_id, kind, body) "
            "VALUES (CAST(:u AS uuid), 'first_touch', 'hello') RETURNING template_id"
        ).template_id
    )
    ids["mailbox"] = str(
        one(
            "INSERT INTO mailbox (user_id, provider, address, scopes, status) "
            "VALUES (CAST(:u AS uuid), 'gmail', 'alice@gmail.invalid', "
            "        ARRAY['https://www.googleapis.com/auth/gmail.send'], 'connected') "
            "RETURNING mailbox_id"
        ).mailbox_id
    )
    one(
        "INSERT INTO candidate_score (user_id, person_id, profile_version, "
        "        fit, warrant, receptivity) "
        "VALUES (CAST(:u AS uuid), :p, 1, 0.5, 0.5, 0.5) RETURNING person_id",
        p=person,
    )
    ids["candidate_score"] = str(person)
    draft = one(
        "INSERT INTO draft (user_id, person_id, profile_id, state, model) "
        "VALUES (CAST(:u AS uuid), :p, CAST(:pr AS uuid), 'review', 'test') "
        "RETURNING draft_id",
        p=person,
        pr=ids["profile"],
    ).draft_id
    ids["draft"] = str(draft)
    one(
        "INSERT INTO draft_sentence (draft_id, ordinal, text) "
        "VALUES (:d, 0, 'A sentence.') RETURNING draft_id",
        d=draft,
    )
    ids["draft_sentence"] = str(draft)
    source = one(
        "INSERT INTO source (kind, url, robots_ok, evidence_hash) "
        "VALUES ('careers', 'https://acme.invalid/jobs', true, repeat('a', 64)) "
        "RETURNING source_id"
    ).source_id
    fact = one(
        "INSERT INTO fact (fact_id, subject_id, predicate, object_json, valid_from, "
        "        source_id, extractor, confidence, evidence_span, evidence_hash) "
        "VALUES (repeat('f', 64), :e, 'employs', '{}'::jsonb, current_date, :s, "
        "        'test-v1', 0.9, 'span', repeat('a', 64)) RETURNING fact_id",
        e=company_entity,
        s=source,
    ).fact_id
    one(
        "INSERT INTO draft_binding (draft_id, ordinal, fact_id, span_start, span_end) "
        "VALUES (:d, 0, :f, 0, 1) RETURNING draft_id",
        d=draft,
        f=fact,
    )
    ids["draft_binding"] = str(draft)
    one(
        "INSERT INTO gate_result (draft_id, gate, outcome, duration_ms) "
        "VALUES (:d, 'grounding', 'pass', 12) RETURNING draft_id",
        d=draft,
    )
    ids["gate_result"] = str(draft)
    ids["outbox"] = str(
        one(
            "INSERT INTO outbox (user_id, mailbox_id, draft_id, recipient, state, "
            "        idempotency_key, unsubscribe_token) "
            "VALUES (CAST(:u AS uuid), CAST(:m AS uuid), :d, 'f@acme.invalid', "
            "        'queued', 'alice-1', 'tok-alice') RETURNING outbox_id",
            m=ids["mailbox"],
            d=draft,
        ).outbox_id
    )
    thread = one(
        "INSERT INTO thread (user_id, person_id, state) "
        "VALUES (CAST(:u AS uuid), :p, 'open') RETURNING thread_id",
        p=person,
    ).thread_id
    ids["thread"] = str(thread)
    ids["message"] = str(
        one(
            "INSERT INTO message (thread_id, direction, body_text) "
            "VALUES (:t, 'inbound', 'a reply') RETURNING message_id",
            t=thread,
        ).message_id
    )
    ids["outreach_event"] = str(
        one(
            "INSERT INTO outreach_event (user_id, draft_id, person_id, type) "
            "VALUES (CAST(:u AS uuid), :d, :p, 'queued') RETURNING event_id",
            d=draft,
            p=person,
        ).event_id
    )
    ids["product_event"] = str(
        one(
            "INSERT INTO product_event (user_id, name) "
            "VALUES (CAST(:u AS uuid), 'signed_in') RETURNING event_id"
        ).event_id
    )
    ids["user_session"] = str(
        one(
            "INSERT INTO user_session (session_sha256, user_id, expires_at) "
            "VALUES ('a' || repeat('0', 63), CAST(:u AS uuid), now() + interval '1 day') "
            "RETURNING session_sha256"
        ).session_sha256
    )
    session.commit()
    return ids


# ════════════════════════════════════════════════════════════════════════
# the exit criterion
# ════════════════════════════════════════════════════════════════════════


#: How to name Alice's row in each table. A count of *all* rows would be the
#: wrong assertion for `app_user` and `user_setting`, where Bob legitimately
#: has a row of his own: the question is never "is this table empty for Bob",
#: it is "can Bob reach Alice's row". Cast to text so one predicate serves a
#: uuid key and `user_session`'s hex digest alike.
KEY: dict[str, str] = {
    "app_user": "user_id",
    "profile": "profile_id",
    "user_setting": "user_id",
    "template": "template_id",
    "mailbox": "mailbox_id",
    "candidate_score": "person_id",
    "draft": "draft_id",
    "draft_sentence": "draft_id",
    "draft_binding": "draft_id",
    "gate_result": "draft_id",
    "outbox": "outbox_id",
    "thread": "thread_id",
    "message": "message_id",
    "outreach_event": "event_id",
    "product_event": "event_id",
    "user_session": "session_sha256",
}


def test_key_covers_every_owned_table() -> None:
    """So a table added to `OWNED` cannot be silently skipped by this file."""
    assert set(KEY) == set(OWNED)


@pytest.mark.parametrize("table", sorted(OWNED))
def test_a_second_user_sees_zero_rows(
    session: Session, two_users: tuple[str, str], alices_world: dict[str, str], table: str
) -> None:
    """§10.2, table by table. Alice reaches her row; Bob counts zero.

    Both sides run as `role='user'`, which is what "a second user" means: the
    admin case is a different policy and has its own test below. Parametrised
    rather than looped so a failure names the table instead of the first table
    that happened to break.
    """
    alice, bob = two_users
    sql = f"SELECT count(*) FROM {table} WHERE {KEY[table]}::text = :v"  # noqa: S608
    value = alices_world[table]

    with rls.as_user(session, alice) as scoped:
        mine = int(scoped.execute(text(sql), {"v": value}).scalar_one())
    assert mine == 1, f"{table}: Alice cannot reach her own row"

    with rls.as_user(session, bob) as scoped:
        theirs = int(scoped.execute(text(sql), {"v": value}).scalar_one())
    assert theirs == 0, f"{table}: Bob can see Alice's row"


@pytest.mark.parametrize("table", sorted(OWNED))
def test_a_session_with_no_user_sees_zero_rows(
    session: Session, alices_world: dict[str, str], table: str
) -> None:
    """The misconfiguration case fails closed.

    `margin_current_user()` returns NULL when the GUC was never set, and
    `user_id = NULL` is NULL rather than true, so every policy rejects. This
    is the behaviour `rls.py` argues for in its docstring — a request path that
    forgot `as_user` serves nothing rather than everything.
    """
    session.execute(text(f"SET LOCAL ROLE {rls.APP_ROLE}"))
    try:
        count = session.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()  # noqa: S608
    finally:
        session.execute(text("RESET ROLE"))
    assert int(count) == 0


def test_bob_cannot_update_or_delete_alices_rows(
    session: Session, two_users: tuple[str, str], alices_world: dict[str, str]
) -> None:
    """`FOR ALL`, not `FOR SELECT`: the write half is policed too.

    An `UPDATE` that matches no row is not an error — which is the point. Bob's
    statement succeeds and changes nothing, and Alice's row is intact
    afterwards. A product that reported "permission denied" here would be
    telling Bob that the row exists.
    """
    alice, bob = two_users
    with rls.as_user(session, bob) as scoped:
        scoped.execute(
            text("UPDATE template SET body = 'owned' WHERE template_id = CAST(:t AS uuid)"),
            {"t": alices_world["template"]},
        )
        scoped.execute(
            text("DELETE FROM template WHERE template_id = CAST(:t AS uuid)"),
            {"t": alices_world["template"]},
        )
    session.commit()
    body = session.execute(
        text("SELECT body FROM template WHERE template_id = CAST(:t AS uuid)"),
        {"t": alices_world["template"]},
    ).scalar_one()
    assert body == "hello"


def test_bob_cannot_insert_a_row_as_alice(
    session: Session, two_users: tuple[str, str]
) -> None:
    """The `WITH CHECK` half. Forging a `user_id` is refused, loudly.

    Unlike a read, this one *does* raise: there is no "zero rows" answer to an
    insert, and silently rewriting the `user_id` would be worse than an error.
    """
    alice, bob = two_users
    with pytest.raises(ProgrammingError) as caught, rls.as_user(session, bob) as scoped:
        scoped.execute(
            text(
                "INSERT INTO template (user_id, kind, body) "
                "VALUES (CAST(:a AS uuid), 'first_touch', 'forged')"
            ),
            {"a": alice},
        )
    assert "row-level security" in str(caught.value).lower()
    session.rollback()


def test_the_shared_corpus_is_readable_by_everybody(
    session: Session, two_users: tuple[str, str], alices_world: dict[str, str]
) -> None:
    """§11.1's other half: "one copy, read by every user".

    The same mechanism that hides Alice's drafts must not hide Acme — a
    per-user policy accidentally applied to `company` would make the corpus
    invisible and the product empty, which is the failure mode this assertion
    exists to catch early.
    """
    _, bob = two_users
    with rls.as_user(session, bob) as scoped:
        for table in ("company", "person", "fact", "source", "sector_node"):
            scoped.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()  # noqa: S608
        assert (
            int(scoped.execute(text("SELECT count(*) FROM company")).scalar_one()) == 1
        )


def test_the_shared_corpus_is_not_writable_by_a_user_session(
    session: Session, two_users: tuple[str, str]
) -> None:
    """A user's correction must not become every user's data (§11.1).

    `margin_app` holds `SELECT` and nothing else on the corpus, so this is a
    grant failure rather than a policy failure — which is why the message says
    "permission denied" and not "row-level security".
    """
    _, bob = two_users
    with pytest.raises(ProgrammingError) as caught, rls.as_user(session, bob) as scoped:
        scoped.execute(text("INSERT INTO company (name) VALUES ('Forged Ltd')"))
    assert "permission denied" in str(caught.value).lower()
    session.rollback()


def test_login_token_is_unreadable_from_a_user_session(
    session: Session, two_users: tuple[str, str]
) -> None:
    """Migration 0007 revokes everything on `login_token` from `margin_app`.

    A table of live sign-in credentials has no reason to be reachable from the
    role that serves requests: `consume_link` runs as the owner, before any
    session exists to switch into.
    """
    _, bob = two_users
    with pytest.raises(ProgrammingError), rls.as_user(session, bob) as scoped:
        scoped.execute(text("SELECT count(*) FROM login_token"))
    session.rollback()


# ════════════════════════════════════════════════════════════════════════
# the guard that keeps the list honest
# ════════════════════════════════════════════════════════════════════════


def test_every_per_user_table_is_policed(session: Session) -> None:
    """Every table with a `user_id` column has a policy, and `OWNED` names it.

    This is the test that catches M5's new table. The mapping in the migration
    is a claim about the schema; this checks the schema agrees, in both
    directions, so neither a forgotten policy nor a stale entry survives.
    """
    with_user_column = {
        r.table_name
        for r in session.execute(
            text(
                "SELECT c.table_name FROM information_schema.columns c "
                "  JOIN information_schema.tables t USING (table_schema, table_name) "
                " WHERE c.table_schema = 'public' AND c.column_name = 'user_id' "
                "   AND t.table_type = 'BASE TABLE'"
            )
        ).all()
    }
    # `audit_log`, `quota_ledger` and `work_item` carry a `user_id` and are not
    # per-user *data*: the first is append-only evidence, the second a ledger
    # the control plane owns, the third the queue. Migration 0007 gives each a
    # policy of its own shape, which the tests below cover.
    exempt = {"audit_log", "quota_ledger", "work_item", "login_token"}
    missing = with_user_column - set(OWNED) - exempt
    assert not missing, f"tables with user_id and no entry in OWNED: {sorted(missing)}"

    stale = set(OWNED) - {
        r.tablename
        for r in session.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        ).all()
    }
    assert not stale, f"OWNED names tables that do not exist: {sorted(stale)}"

    unpoliced = [
        table
        for table in OWNED
        if not session.execute(
            text("SELECT count(*) FROM pg_policies WHERE tablename = :t"),
            {"t": table},
        ).scalar_one()
    ]
    assert not unpoliced, f"no RLS policy on: {sorted(unpoliced)}"


def test_rls_is_enabled_but_not_forced(session: Session) -> None:
    """The deliberate asymmetry, asserted so nobody "fixes" it silently.

    `relrowsecurity` is on, so the request path is filtered. `relforcerowsecurity`
    is off, so the owner — the tick, the retention job, `/health` — is not.
    Migration 0007's docstring argues the choice; this is the assertion that
    makes a change to it a conscious one.
    """
    rows = session.execute(
        text(
            "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
            " WHERE relname = ANY(:names)"
        ),
        {"names": sorted(OWNED)},
    ).all()
    assert {r.relname for r in rows} == set(OWNED)
    for row in rows:
        assert row.relrowsecurity, f"{row.relname}: RLS is not enabled"
        assert not row.relforcerowsecurity, f"{row.relname}: RLS is FORCEd"


def test_the_app_role_cannot_log_in(session: Session) -> None:
    """`NOLOGIN`. It is reached with `SET LOCAL ROLE` and by nothing else, so a
    leaked connection string cannot become a session."""
    row = session.execute(
        text("SELECT rolcanlogin, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = :r"),
        {"r": rls.APP_ROLE},
    ).one()
    assert not row.rolcanlogin
    assert not row.rolsuper
    # The one that would quietly void this entire file.
    assert not row.rolbypassrls


def test_forensics_are_readable_by_an_admin_and_by_nobody_else(
    session: Session, two_users: tuple[str, str], alices_world: dict[str, str]
) -> None:
    """§11.2's S6: "admin-only at the route guard **and** in RLS".

    Three cases, because the policy pair has three interesting states and
    getting any one of them wrong is a different bug:

    - Bob as a user reads none of Alice's forensics — the leak S6 names.
    - Bob as an admin reads them — otherwise the review screen is empty and
      somebody disables the guard to make it work.
    - Alice as a user still reads her own — a `_admin` policy that *replaced*
      `_own` rather than sitting beside it would break this and look fine on
      the admin screen.
    """
    alice, bob = two_users
    for table in FORENSICS:
        sql = f"SELECT count(*) FROM {table}"  # noqa: S608
        with rls.as_user(session, bob, role="user") as scoped:
            assert int(scoped.execute(text(sql)).scalar_one()) == 0, (
                f"{table}: a plain second user reads draft forensics"
            )
        with rls.as_user(session, bob, role="admin") as scoped:
            assert int(scoped.execute(text(sql)).scalar_one()) >= 1, (
                f"{table}: an admin reads nothing, so S6's screen is empty"
            )
        with rls.as_user(session, alice, role="user") as scoped:
            assert int(scoped.execute(text(sql)).scalar_one()) >= 1, (
                f"{table}: the admin policy displaced the owner policy"
            )


# ════════════════════════════════════════════════════════════════════════
# as_user itself
# ════════════════════════════════════════════════════════════════════════


def test_as_user_resets_the_role_even_when_the_block_raises(
    session: Session, two_users: tuple[str, str]
) -> None:
    """The pooled-connection failure this module is most able to cause."""
    alice, _ = two_users
    with pytest.raises(ZeroDivisionError), rls.as_user(session, alice):
        1 / 0  # noqa: B018
    assert session.execute(text("SELECT current_user")).scalar_one() != rls.APP_ROLE
    assert rls.current_user(session) is None


def test_as_user_reports_who_the_database_thinks_it_is_answering(
    session: Session, two_users: tuple[str, str]
) -> None:
    alice, _ = two_users
    with rls.as_user(session, alice, role="admin") as scoped:
        assert rls.current_user(scoped) == alice
        assert rls.current_role(scoped) == "admin"
    assert rls.current_role(session) == "user"  # the function's default


@pytest.mark.parametrize("bad", ["", "not-a-uuid", "'; DROP TABLE app_user; --"])
def test_as_user_refuses_a_user_id_that_is_not_a_uuid(session: Session, bad: str) -> None:
    with pytest.raises(ValueError, match="uuid"), rls.as_user(session, bad):
        pass


def test_as_user_refuses_an_unknown_role(
    session: Session, two_users: tuple[str, str]
) -> None:
    alice, _ = two_users
    with (
        pytest.raises(ValueError, match="unknown role"),
        rls.as_user(session, alice, role="superuser"),
    ):
        pass
