"""The boundary — §11.1's second failure mode, as a context manager.

§11.1 names two ways to get the shared/private split wrong, and this module
exists for the second:

> **Too shared** — one user's drafts, replies and mailbox become visible to
> another. Postgres row-level security on `user_id` is the mechanism, and the
> CI suite asserts it by running every query as a second user and expecting
> zero rows.

Migration 0007 created the policies. This is the only door into them.

**Why a role switch and not a `WHERE` clause.** A `WHERE user_id = :me` on
every query is a filter each new query has to remember, and the one that
forgets is a data leak that no test will find unless somebody writes that exact
test. A policy is a filter the database applies to statements nobody has
written yet, which is the only kind that holds up across a codebase that is
still growing. The cost is one `SET LOCAL ROLE` per request.

**Why `SET LOCAL` and not `SET`.** `SET LOCAL ROLE` and `set_config(..., true)`
are both scoped to the surrounding transaction, so a connection returned to the
pool cannot carry one user's identity into another user's request. That is the
failure this module is most able to cause and the reason `as_user()` is a
context manager that rolls its transaction back or commits it rather than a
pair of functions somebody can call half of.

**The control plane does not come through here.** It runs as the table owner,
which `ENABLE ROW LEVEL SECURITY` (not `FORCE`) leaves unfiltered — deliberately,
because the tick embeds a corpus, the retention job deletes across users and
`/health` counts every queue. Migration 0007's docstring argues that choice;
the consequence for this module is that `as_user()` is for the *request* path,
and a handler that wraps itself in it has misunderstood which half it is in.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Final

from sqlalchemy import text
from sqlalchemy.orm import Session

log = logging.getLogger("margin.account.rls")

#: Migration 0007's role. Not a login role.
APP_ROLE: Final = "margin_app"

#: The two session variables the policies read. `margin_current_user()` and
#: `margin_current_role()` are the SQL side of these.
USER_GUC: Final = "margin.user_id"
ROLE_GUC: Final = "margin.role"

_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

#: §11.2: `user` | `admin`. Checked here as well as by `app_user`'s CHECK,
#: because this value is what the admin RLS policy reads and a value that
#: reached it from outside the enum would be a privilege decision made by a
#: typo.
ROLES: Final[frozenset[str]] = frozenset({"user", "admin"})


@contextmanager
def as_user(session: Session, user_id: str, *, role: str = "user") -> Iterator[Session]:
    """Run a block as `user_id`, subject to every row-level security policy.

    ```python
    with db_session() as s, as_user(s, user_id):
        drafts = s.execute(text("SELECT * FROM draft")).all()   # theirs only
    ```

    The `user_id` is validated as a UUID before it is interpolated into
    `set_config`. It is passed as a bind parameter, so this is belt and braces
    — but the value decides what every policy in the database returns, and
    "the thing that decides what you can see is checked twice" is the right
    posture for it.

    On the way out the role is reset even if the block raised. A connection
    returned to the pool still wearing `margin_app` would run the control
    plane's next statement under a user's policies, which fails closed (zero
    rows) rather than open — but silently, and a silently empty tick is the
    §9.11 failure mode this repository keeps naming.
    """
    if not _UUID.match(user_id or ""):
        raise ValueError(f"as_user needs a uuid, got {user_id!r}")
    if role not in ROLES:
        raise ValueError(f"unknown role {role!r}; §11.2 has {sorted(ROLES)}")
    session.execute(text(f"SET LOCAL ROLE {APP_ROLE}"))
    session.execute(
        text("SELECT set_config(:k, :v, true)"), {"k": USER_GUC, "v": user_id}
    )
    session.execute(text("SELECT set_config(:k, :v, true)"), {"k": ROLE_GUC, "v": role})
    try:
        yield session
    finally:
        # `RESET ROLE` rather than `SET ROLE postgres`: the owner's name is
        # deployment-specific (`postgres` locally, something else on Supabase),
        # and naming it here would be a second place that has to agree.
        #
        # The `except` is not defensive padding. When the block raised because
        # a *statement* failed — an RLS `WITH CHECK` rejection, a missing
        # grant — the transaction is aborted, and every statement in here then
        # fails with `InFailedSqlTransaction`. Raising that from a `finally`
        # replaces the real error with a meaningless one: the caller asked why
        # their insert was refused and is told the transaction is aborted.
        #
        # Nothing is lost by swallowing it. `SET LOCAL ROLE` and
        # `set_config(..., true)` are transaction-scoped by construction, so
        # the rollback that must follow an aborted transaction undoes them
        # whether or not these three statements ran. That is the same property
        # the module docstring relies on, used here for a second purpose.
        try:
            session.execute(text("RESET ROLE"))
            session.execute(text("SELECT set_config(:k, '', true)"), {"k": USER_GUC})
            session.execute(text("SELECT set_config(:k, '', true)"), {"k": ROLE_GUC})
        except Exception:  # noqa: BLE001 - see above; the rollback is the reset
            log.debug("as_user could not reset in place; the rollback will", exc_info=True)


def current_user(session: Session) -> str | None:
    """Whom the database currently thinks it is answering. `None` outside
    `as_user`.

    Reads it through the same function the policies read, so a test asserting
    "this session is scoped to Alice" is asserting the thing the policies
    actually use rather than a Python variable that agrees with it.
    """
    # `str`, not psycopg's `UUID`: the annotation says `str | None`, every
    # caller compares it against a `Principal.user_id` (a string), and a
    # comparison that is False because one side is a `UUID` object is the
    # quietest possible way for an identity check to be wrong.
    value: object = session.execute(text("SELECT margin_current_user()")).scalar_one()
    return None if value is None else str(value)


def current_role(session: Session) -> str:
    return session.execute(text("SELECT margin_current_role()")).scalar_one()
