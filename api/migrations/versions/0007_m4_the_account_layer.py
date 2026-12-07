"""M4 — the account layer: identity, the RLS boundary, and three audit verbs.

Appendix B already carried every per-user table with `user_id` on it from
migration 0001, because §10.1 principle 5 says retrofitting an owner column
across a live schema is the most expensive migration available. So this
migration adds very little schema and almost all of the *enforcement* — which
is the part §11.1 says the CI suite has to assert rather than describe:

> **Too shared** — one user's drafts, replies and mailbox become visible to
> another. Postgres row-level security on `user_id` is the mechanism, and the
> CI suite asserts it by running every query as a second user and expecting
> zero rows.

## 1. Two tables, because the sign-in §11.2 specifies is not available here

§11.2 specifies Supabase Auth: magic link only, no password chosen, stored,
hashed, reset or leaked. That decision is kept — there is still no password
anywhere in this schema — but the *implementation* cannot be Supabase's in this
repository, and ADR-0005 records why: the suite runs against a local Postgres
with no network (§13: "fake the network, never the database"), and §0.4 forbids
a key in the repository, so a hosted identity provider cannot be in the path
that every test exercises. `login_token` and `user_session` are the same
mechanism with the same properties, owned here:

- **Nothing reversible is stored.** Both tables hold `sha256` of a token that
  exists exactly once, in the link that was sent. A database dump yields no
  usable credential, which is the same property as §11.3's encrypted refresh
  token and for the same reason.
- **A magic link is single-use and short-lived.** `consumed_at` and
  `expires_at` are both enforced in the `UPDATE` that consumes it, so two
  requests racing on one link cannot both win.
- **A session can be revoked without being deleted.** `revoked_at` rather than
  a `DELETE`, because "this session was ended at 14:02" is the kind of thing
  §11.8's forensics and §9.10's audit log need to be able to read back.

## 2. Row-level security, and the one place it does *not* apply

Enabled on the per-user half of Appendix B, with policies keyed on
`current_setting('margin.user_id')`. Four of those tables have no `user_id` of
their own — `draft_sentence`, `draft_binding` and `gate_result` hang off a
draft, `message` off a thread — so their policies join to the owner rather
than inventing a denormalised column. A denormalised `user_id` on a sentence
would be a second source of truth about who owns a draft, and the two would
disagree the first time a draft moved.

**`ENABLE` and not `FORCE`.** The table owner therefore bypasses the policies,
and that is the design rather than an oversight: the control plane is the
owner, and it legitimately reads every user's rows — the tick embeds a corpus,
the retention job deletes across users, `/health` counts queue depth.
`FORCE ROW LEVEL SECURITY` would subject the owner to the policies too, which
on a deployment where the schema owner is not a superuser (Supabase) would stop
the control plane dead. The boundary is drawn at the *role* instead:
`margin_app` is granted exactly the per-user tables and is subject to every
policy, and `margin.account.rls.as_user()` is the only way into it.

**`margin_app` is `NOLOGIN`.** It is reached with `SET LOCAL ROLE` inside an
existing transaction, never by connecting as it, so there is no password to
store and no second connection pool to size. It also means the role cannot be
used from outside the application at all.

**Admin is in RLS, not only in a route guard.** §11.2: S6 — draft forensics —
"must not be one URL guess away". So the four forensics tables carry a second
policy admitting `current_setting('margin.role') = 'admin'`, and the guard on
the route is the second control rather than the only one.

## 3. Three audit verbs, and one that was already being written

`audit_log`'s `CHECK` listed eight actions. `margin.app`'s ER-decision route
has been writing `er.human_merge` since M1, which is **not** in that list — so
the insert raised, the route's `except` turned it into a 503, and a human merge
recorded in `er_decision` silently failed to reach the audit log. No test
covered it because the route's success path had no test at all. The vocabulary
now carries `er_decision`, and `tests/test_m4_audit.py` asserts the route's
whole effect rather than its status code.

The other verbs are M4's own: `login`, `export` and `account_delete`.
§11.11 keeps audit rows after `DELETE /me`, reduced to a hashed subject, so the
deletion of an account has to be a row in the log that survives it — which it
can only be if the vocabulary admits the word.

Forward-only (§11.13); `downgrade()` raises.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


#: The role the per-user request path runs as. Not a login role: it is reached
#: with `SET LOCAL ROLE` inside a transaction that the control plane's own
#: connection opened.
APP_ROLE = "margin_app"

#: Appendix B's per-user half, and the column each one's owner is named by.
#: `None` means the ownership is indirect and the policy joins for it.
OWNED: dict[str, str | None] = {
    "app_user": "user_id",
    "profile": "user_id",
    "user_setting": "user_id",
    "template": "user_id",
    "mailbox": "user_id",
    "candidate_score": "user_id",
    "draft": "user_id",
    "draft_sentence": None,  # via draft
    "draft_binding": None,  # via draft
    "gate_result": None,  # via draft
    "outbox": "user_id",
    "thread": "user_id",
    "message": None,  # via thread
    "outreach_event": "user_id",
    "product_event": "user_id",
    "user_session": "user_id",
}

#: §11.2: "S6 — draft forensics — is admin-only at the route guard **and** in
#: RLS, because a screen that exposes every prompt, every completion and every
#: SMTP transcript must not be one URL guess away."
FORENSICS = ("draft", "draft_sentence", "draft_binding", "gate_result")

#: The indirect policies, written out rather than generated, because the join
#: is the security property and a reader should be able to see it.
VIA = {
    "draft_sentence": (
        "EXISTS (SELECT 1 FROM draft d WHERE d.draft_id = draft_sentence.draft_id"
        "   AND d.user_id = margin_current_user())"
    ),
    "draft_binding": (
        "EXISTS (SELECT 1 FROM draft d WHERE d.draft_id = draft_binding.draft_id"
        "   AND d.user_id = margin_current_user())"
    ),
    "gate_result": (
        "EXISTS (SELECT 1 FROM draft d WHERE d.draft_id = gate_result.draft_id"
        "   AND d.user_id = margin_current_user())"
    ),
    "message": (
        "EXISTS (SELECT 1 FROM thread t WHERE t.thread_id = message.thread_id"
        "   AND t.user_id = margin_current_user())"
    ),
}

#: Read once per row by every policy, so it is a function rather than a
#: repeated `current_setting(...)::uuid`:
#:
#: - `true` as the second argument means *missing is NULL, not an error*. A
#:   connection that has not called `as_user()` must see nothing, not raise —
#:   the control plane runs as the owner and never reaches a policy, so a raise
#:   here would only ever fire on a misconfigured request path, where "zero
#:   rows" is the safe answer and an exception is a 500 with a stack trace.
#: - `NULLIF(..., '')` because `set_config` stores the empty string for a
#:   cleared GUC and `''::uuid` is a syntax error.
#: - `STABLE` and not `IMMUTABLE`: it reads session state. Marking it immutable
#:   would let Postgres fold it into a cached plan, which is precisely how an
#:   RLS predicate stops depending on who is asking.
CURRENT_USER_FN = """
CREATE OR REPLACE FUNCTION margin_current_user() RETURNS uuid
LANGUAGE sql STABLE AS $$
  SELECT nullif(current_setting('margin.user_id', true), '')::uuid
$$
"""

CURRENT_ROLE_FN = """
CREATE OR REPLACE FUNCTION margin_current_role() RETURNS text
LANGUAGE sql STABLE AS $$
  SELECT coalesce(nullif(current_setting('margin.role', true), ''), 'user')
$$
"""


def upgrade() -> None:
    # ── 1. identity ─────────────────────────────────────────────────────
    op.create_table(
        "login_token",
        sa.Column("token_sha256", sa.String(64), primary_key=True),
        # The address the link was sent to, not a user id: §11.2's sign-in is
        # also the sign-up, and the user row may not exist yet.
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("expires_at > created_at", name=op.f("ck_login_token_expiry_future")),
    )
    op.create_index("ix_login_token_email", "login_token", ["email"])
    op.create_index(
        "ix_login_token_expires_at",
        "login_token",
        ["expires_at"],
        postgresql_where=sa.text("consumed_at IS NULL"),
    )

    op.create_table(
        "user_session",
        sa.Column("session_sha256", sa.String(64), primary_key=True),
        sa.Column(
            "user_id",
            sa.dialects.postgresql.UUID(as_uuid=False),
            sa.ForeignKey("app_user.user_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("expires_at > created_at", name=op.f("ck_user_session_expiry_future")),
    )
    op.create_index(
        "ix_user_session_user_id",
        "user_session",
        ["user_id"],
        postgresql_where=sa.text("revoked_at IS NULL"),
    )

    # ── 2. the audit vocabulary ─────────────────────────────────────────
    # The name is given raw rather than through the `ck` naming convention,
    # which would prefix it a second time: migration 0001 created it as
    # `ck_audit_log_action` via `op.f()`.
    op.execute("ALTER TABLE audit_log DROP CONSTRAINT ck_audit_log_action")
    op.create_check_constraint(
        "action",
        "audit_log",
        "action IN ('send','approve','mailbox_connect','mailbox_revoke','erasure',"
        "'forensics_view','sending_setting_change','retention_delete',"
        "'login','export','account_delete','er_decision','unsubscribe')",
    )

    # ── 3. the RLS boundary ─────────────────────────────────────────────
    op.execute(CURRENT_USER_FN)
    op.execute(CURRENT_ROLE_FN)
    op.execute(
        f"""
        DO $$
        BEGIN
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
            CREATE ROLE {APP_ROLE} NOLOGIN;
          END IF;
        END $$
        """
    )
    # Membership, so the connection that owns these tables can actually reach
    # the role. `SET LOCAL ROLE` is free for a superuser and refused for
    # everybody else without this grant, which means that without it the whole
    # boundary works locally (where Postgres runs as `postgres`) and raises
    # `permission denied to set role` on any managed deployment — the worst
    # possible place to discover it. `CURRENT_USER` rather than a named role
    # because the owner's name is deployment-specific; `rls.as_user` makes the
    # same argument for `RESET ROLE`.
    op.execute(f"GRANT {APP_ROLE} TO CURRENT_USER")
    op.execute(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}")

    # The shared corpus is readable and not writable by a user's session.
    # §11.1: "one copy, read by every user" — a request path that could write
    # to `fact` or `company` would make one user's correction another user's
    # data, which is the whole distinction this grant draws.
    for table in (
        "entity",
        "entity_block",
        "entity_merge",
        "er_decision",
        "company",
        "person",
        "affiliation",
        "source",
        "fact",
        "survivorship_rule",
        "email_candidate",
        "email_pattern",
        "sector_node",
    ):
        op.execute(f"GRANT SELECT ON {table} TO {APP_ROLE}")

    # `suppression` is the deliberate exception (§11.1, §11.5): global, and
    # writable from a user's session, because `POST /u/{token}` writes it with
    # no session at all and an unsubscribe given to one user binds every user.
    op.execute(f"GRANT SELECT, INSERT ON suppression TO {APP_ROLE}")

    # Append-only from a session, and the log's own trigger (migration 0001)
    # refuses UPDATE and DELETE regardless of grant.
    op.execute(f"GRANT SELECT, INSERT ON audit_log TO {APP_ROLE}")
    op.execute(f"GRANT USAGE, SELECT ON SEQUENCE audit_log_audit_id_seq TO {APP_ROLE}")

    for table, column in OWNED.items():
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {APP_ROLE}")
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        predicate = (
            VIA[table] if column is None else f"{table}.{column} = margin_current_user()"
        )
        # One policy for ALL rather than four: the predicate is identical for
        # read and write, and a split would allow the two to drift — which is
        # how an RLS deployment ends up readable-but-not-writable by its owner,
        # or worse, the reverse.
        op.execute(
            f"""
            CREATE POLICY {table}_own ON {table}
              FOR ALL TO {APP_ROLE}
              USING ({predicate})
              WITH CHECK ({predicate})
            """
        )
        if table in FORENSICS:
            op.execute(
                f"""
                CREATE POLICY {table}_admin ON {table}
                  FOR SELECT TO {APP_ROLE}
                  USING (margin_current_role() = 'admin')
                """
            )

    # `work_item`: a user's session needs to enqueue its own work — a draft to
    # generate, a message to send — and must not see anybody else's. `user_id`
    # is nullable here (corpus work has none), and a NULL owner is *not* the
    # session's: `= margin_current_user()` is already NULL-safe in that
    # direction, so a corpus row is invisible to every session.
    op.execute(f"GRANT SELECT, INSERT ON work_item TO {APP_ROLE}")
    op.execute(f"GRANT USAGE, SELECT ON SEQUENCE work_item_work_id_seq TO {APP_ROLE}")
    op.execute("ALTER TABLE work_item ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY work_item_own ON work_item
          FOR ALL TO {APP_ROLE}
          USING (work_item.user_id = margin_current_user())
          WITH CHECK (work_item.user_id = margin_current_user())
        """
    )

    # `quota_ledger` holds both scopes in one table (Appendix B note 2), so the
    # policy is the scope: a user may read and charge their own rows and must
    # not see the platform's. Insert is needed because `quota._ensure` creates
    # the window's row on first use, which for a per-user resource happens
    # inside the user's own request.
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON quota_ledger TO {APP_ROLE}")
    op.execute("ALTER TABLE quota_ledger ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY quota_ledger_own ON quota_ledger
          FOR ALL TO {APP_ROLE}
          USING (quota_ledger.user_id = margin_current_user())
          WITH CHECK (quota_ledger.user_id = margin_current_user())
        """
    )

    # `login_token` is deliberately **not** granted. It is read before anybody
    # is authenticated, so it cannot be protected by a policy keyed on the
    # current user; the control plane reads it as the owner, and a session role
    # that could read it could enumerate pending sign-in links.
    op.execute(f"REVOKE ALL ON login_token FROM {APP_ROLE}")


def downgrade() -> None:
    raise RuntimeError(
        "Migrations are forward-only (BLUEPRINT.md §11.13). "
        "Restore from a backup (§9.9) and roll forward."
    )
