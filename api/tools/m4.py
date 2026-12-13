"""M4's operator CLI — sign somebody in, climb the warmup ladder, prove the RLS.

    python -m tools.m4 link alice@example.invalid   # a magic link, on stdout
    python -m tools.m4 link a@x.invalid --tz Asia/Kolkata   # ...for an account in IST
    python -m tools.m4 whoami <session-token>       # resolve a session
    python -m tools.m4 sessions                     # live sessions, by user
    python -m tools.m4 warmup                       # advance every mailbox
    python -m tools.m4 mailboxes                    # who has connected what
    python -m tools.m4 connect-local me@x.invalid   # a mailbox with no provider
    python -m tools.m4 suppression                  # §11.5's list, counted
    python -m tools.m4 prune                        # spent credentials, gone
    python -m tools.m4 exit-test                    # §10.2's M4 criteria
    python -m tools.m4 report                       # everything, to eval/results/

Three of these need their reasoning on the record.

**`link` is the only sign-in path that works.** §11.2 has no password, M8 owns
the mail path, and `AUTH_LINK_IN_RESPONSE` defaults to false because a
reachable deployment with it on would let anybody sign in as anybody by typing
their address. So until M8 the link is printed here, by somebody with database
access, which is the right set of people to be able to do it. The token is
printed once and stored as a sha256; there is no command to read it back.

**`warmup` is called by hand as well as by the nightly cadence.**
`mailbox.advance_warmup` is not idempotent within a day — see its docstring for
why that is a column nobody else needs — so the mitigation is that this command
prints what it did. Running it twice in one night costs one day of warmup,
which is recoverable; a `last_warmed_at` column to prevent it would be a
schema change serving one command.

**`connect-local` exists so the M8 and M9 drills can run from a clean
checkout, and it refuses to run anywhere a credential could be used.** §0.4
forbids a credential in this repository, so there is no OAuth client and
`POST /mailbox/connect/gmail` cannot complete. But the send path and the reply
loop both begin at a `mailbox` row — the warmup ladder, the per-domain bucket,
the sending domain, the poll cursor — and without one, two milestones' exit
drills cannot start. So this writes a row whose grant is a placeholder string,
sealed by the same `crypto.seal` as a real one, and it **refuses unless both
transports are already incapable of reaching a provider**: `SEND_TRANSPORT`
must not be `gmail` and `REPLY_INBOX` must not be `gmail`. With `record` and
`bag` the placeholder is never handed to anything that would present it, and
the refusal is the thing that makes the command safe rather than the operator
remembering. It is not a mock of a mailbox: it is a real row, under the real
unique constraint, starting on day 1 of the real ladder, and `mailboxes` marks
it `local placeholder` so nobody mistakes it for a grant.

**`exit-test` runs the RLS assertion against the live database**, not against a
fixture. §10.2's criterion is "RLS asserted by running every query as a second
user and expecting zero rows", and `tests/test_m4_rls.py` asserts it on a test
database built by migrations. That is the right place for the gate, but it
proves the migration is correct rather than that *this* deployment applied it:
a policy dropped by hand, a table added without one, or `margin_app` granted
`BYPASSRLS` would all pass CI and fail here. This command reads
`pg_policies`, `pg_class.relrowsecurity` and `pg_roles` in the database it is
pointed at and says which it found.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402

from margin.account import auth, consent, mailbox, rls  # noqa: E402
from margin.config import settings  # noqa: E402
from margin.db import session as db_session  # noqa: E402

RESULTS = Path(__file__).resolve().parents[2] / "eval" / "results"


# ════════════════════════════════════════════════════════════════════════
# identity
# ════════════════════════════════════════════════════════════════════════


def _zone(value: str) -> str:
    """`--tz`, checked here. The web route drops a zone that does not resolve,
    because a browser's guess must not block a sign-in; an operator's typo is
    worth an error instead, or the account starts in UTC and nobody notices."""
    if not auth.valid_timezone(value):
        raise argparse.ArgumentTypeError(f"{value!r} is not an IANA timezone, e.g. Asia/Kolkata")
    return value


def cmd_link(args: argparse.Namespace) -> dict[str, Any]:
    with db_session() as s:
        link = auth.request_link(s, args.email)
        s.commit()
    return {
        "email": link.email,
        "expires_at": link.expires_at.isoformat(),
        # The zone only reaches an account this link creates; one that exists
        # keeps its own.
        "url": auth.callback_url(settings().public_base_url, link.token, args.tz),
        "note": (
            "Printed once. The database holds a sha256 of this token and there "
            "is no command to read it back (§11.2)."
        ),
    }


def cmd_whoami(args: argparse.Namespace) -> dict[str, Any]:
    with db_session() as s:
        principal = auth.authenticate(s, args.token)
        if principal is None:
            return {
                "resolved": False,
                "note": (
                    "Expired, revoked, never issued, or the user is deleted. "
                    "These are deliberately indistinguishable (§11.2)."
                ),
            }
        out = auth.describe(s, principal)
        out["mailboxes"] = mailbox.listing(s, principal.user_id)
        s.commit()
    out["resolved"] = True
    return out


def cmd_sessions(args: argparse.Namespace) -> dict[str, Any]:
    """Live sessions per user. No tokens, not even hashed ones."""
    with db_session() as s:
        rows = s.execute(
            text(
                """
                SELECT u.email,
                       count(*) FILTER (
                         WHERE s.revoked_at IS NULL AND s.expires_at > now()
                       ) AS live,
                       count(*) FILTER (WHERE s.revoked_at IS NOT NULL) AS revoked,
                       max(s.last_seen_at) AS last_seen
                  FROM user_session s JOIN app_user u USING (user_id)
                 GROUP BY u.email ORDER BY max(s.last_seen_at) DESC NULLS LAST
                """
            )
        ).all()
    return {
        "users": [
            {
                "email": r.email,
                "live": int(r.live),
                "revoked": int(r.revoked),
                "last_seen": None if r.last_seen is None else r.last_seen.isoformat(),
            }
            for r in rows
        ]
    }


def cmd_prune(args: argparse.Namespace) -> dict[str, Any]:
    with db_session() as s:
        out = auth.prune(s)
        s.commit()
    return out


# ════════════════════════════════════════════════════════════════════════
# the mailbox
# ════════════════════════════════════════════════════════════════════════


def cmd_warmup(args: argparse.Namespace) -> dict[str, Any]:
    with db_session() as s:
        before = {
            str(r.mailbox_id): (r.address, int(r.warmup_day), int(r.daily_cap))
            for r in s.execute(
                text(
                    "SELECT mailbox_id, address, warmup_day, daily_cap FROM mailbox "
                    " WHERE status = 'connected'"
                )
            ).all()
        }
        out = mailbox.advance_warmup(s)
        after = {
            str(r.mailbox_id): (int(r.warmup_day), int(r.daily_cap))
            for r in s.execute(
                text("SELECT mailbox_id, warmup_day, daily_cap FROM mailbox")
            ).all()
        }
        s.commit()
    # Printed rather than summarised, because this is the stated mitigation for
    # the ladder not being idempotent within a day: an operator who ran it
    # twice can see that it happened.
    out["moved"] = [
        {
            "address": address,
            "day": f"{was_day} -> {after[mailbox_id][0]}",
            "daily_cap": f"{was_cap} -> {after[mailbox_id][1]}",
        }
        for mailbox_id, (address, was_day, was_cap) in sorted(before.items())
        if mailbox_id in after
    ]
    return out


def _user(session: Any, email: str) -> str:
    """The account id for an address, or a refusal that says how to make one."""
    row = session.execute(
        text("SELECT user_id FROM app_user WHERE lower(email) = lower(:e)"), {"e": email}
    ).first()
    if row is None:
        raise SystemExit(
            f"no account for {email!r}. `python -m tools.m4 link {email}` issues one."
        )
    return str(row[0])


#: What `connect-local` stores instead of a refresh token. It is not a token
#: shape and is not meant to be: anything that presented this to Google would
#: fail, loudly, which is the desired behaviour if the two guards below are
#: ever defeated.
LOCAL_PLACEHOLDER = "local-drill-placeholder-not-a-grant"


def cmd_connect_local(args: argparse.Namespace) -> dict[str, Any]:
    """A `mailbox` row with a placeholder grant, for the M8 and M9 drills.

    Refuses unless neither transport can reach a provider. See the module
    docstring: the refusal is what makes this safe, so it is checked here and
    not left to the operator.
    """
    cfg = settings()
    send = cfg.send_transport.strip().lower()
    inbox = cfg.reply_inbox.strip().lower()
    if send == "gmail" or inbox == "gmail":
        raise SystemExit(
            f"refusing: SEND_TRANSPORT={send!r} and REPLY_INBOX={inbox!r}, and this "
            "command only writes a placeholder grant where neither can reach a "
            "provider. Set SEND_TRANSPORT=record and REPLY_INBOX=bag, or connect a "
            "real mailbox through POST /mailbox/connect/gmail."
        )
    with db_session() as s:
        user_id = _user(s, args.email)
        connected = mailbox.connect(
            session=s,
            user_id=user_id,
            address=args.address,
            refresh_token=LOCAL_PLACEHOLDER,
            display_name="local placeholder (no provider)",
        )
        s.commit()
    return {
        "mailbox_id": connected.mailbox_id,
        "address": args.address,
        "owner": args.email,
        "warmup_day": 1,
        "grant": "placeholder",
        "send_transport": send,
        "reply_inbox": inbox,
        "note": (
            "A real row under the real constraints, holding a string no provider "
            "will accept. Nothing here can send or read mail; what it unblocks is "
            "the outbox, the ladder, the bucket and the poll cursor."
        ),
    }


def cmd_mailboxes(args: argparse.Namespace) -> dict[str, Any]:
    with db_session() as s:
        rows = s.execute(
            text(
                """
                SELECT u.email AS owner, m.address, m.provider, m.status,
                       m.warmup_day, m.daily_cap, m.scopes,
                       m.refresh_token IS NOT NULL AS holds_grant
                  FROM mailbox m JOIN app_user u USING (user_id)
                 ORDER BY u.email, m.address
                """
            )
        ).all()
    return {
        "mailboxes": [
            {
                "owner": r.owner,
                "address": r.address,
                "provider": r.provider,
                "status": r.status,
                "warmup_day": int(r.warmup_day),
                "daily_cap": int(r.daily_cap),
                "holds_grant": bool(r.holds_grant),
                "scopes": list(r.scopes),
            }
            for r in rows
        ],
        "ladder": [{"from_day": d, "daily_cap": c} for d, c in mailbox.WARMUP_LADDER],
    }


def cmd_suppression(args: argparse.Namespace) -> dict[str, Any]:
    """Counts. The table is a list of people who asked not to be contacted, and
    a command that printed it would be the worst thing here to leak."""
    with db_session() as s:
        return consent.status(s)


# ════════════════════════════════════════════════════════════════════════
# §10.2's exit criteria
# ════════════════════════════════════════════════════════════════════════

#: Read from the migration, for the same reason `tests/test_m4_rls.py` reads it:
#: a list copied here would stop agreeing with the policies the moment M5 adds
#: a table.
def _owned() -> dict[str, str | None]:
    import importlib.util

    path = (
        Path(__file__).resolve().parents[1]
        / "migrations"
        / "versions"
        / "0007_m4_the_account_layer.py"
    )
    spec = importlib.util.spec_from_file_location("m4_migration", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.OWNED


def _rls_report(session: Any) -> dict[str, Any]:
    owned = _owned()
    policies = {
        r.tablename
        for r in session.execute(
            text("SELECT DISTINCT tablename FROM pg_policies WHERE schemaname='public'")
        ).all()
    }
    enabled = {
        r.relname: (bool(r.relrowsecurity), bool(r.relforcerowsecurity))
        for r in session.execute(
            text(
                "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                " WHERE relname = ANY(:names)"
            ),
            {"names": sorted(owned)},
        ).all()
    }
    role = session.execute(
        text(
            "SELECT rolcanlogin, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = :r"
        ),
        {"r": rls.APP_ROLE},
    ).first()

    # The live check, not the schema check: two users, one row, zero rows.
    # Rolled back, so the command is safe to run against a real database.
    leaks: list[str] = []
    probe: dict[str, Any] = {"ran": False}
    try:
        pair = session.execute(
            text(
                "INSERT INTO app_user (email) VALUES "
                "('m4-probe-a@example.invalid'), ('m4-probe-b@example.invalid') "
                "RETURNING user_id"
            )
        ).all()
        a, b = (str(r.user_id) for r in pair)
        session.execute(
            text(
                "INSERT INTO template (user_id, kind, body) "
                "VALUES (CAST(:u AS uuid), 'first_touch', 'probe')"
            ),
            {"u": a},
        )
        with rls.as_user(session, a) as scoped:
            mine = int(
                scoped.execute(text("SELECT count(*) FROM template")).scalar_one()
            )
        with rls.as_user(session, b) as scoped:
            theirs = int(
                scoped.execute(text("SELECT count(*) FROM template")).scalar_one()
            )
        probe = {"ran": True, "owner_sees": mine, "second_user_sees": theirs}
        if mine != 1 or theirs != 0:
            leaks.append("the live two-user probe did not return 1 and 0")
    finally:
        session.rollback()

    missing_policy = sorted(set(owned) - policies)
    not_enabled = sorted(t for t, (on, _) in enabled.items() if not on)
    forced = sorted(t for t, (_, force) in enabled.items() if force)
    if missing_policy:
        leaks.append(f"no policy on: {missing_policy}")
    if not_enabled:
        leaks.append(f"RLS not enabled on: {not_enabled}")
    if role is None:
        leaks.append(f"the role {rls.APP_ROLE} does not exist")
    elif role.rolbypassrls or role.rolsuper:
        leaks.append(f"{rls.APP_ROLE} can bypass row-level security")

    return {
        "tables_expected": len(owned),
        "tables_with_a_policy": len(set(owned) & policies),
        "missing_a_policy": missing_policy,
        "rls_not_enabled": not_enabled,
        # Not a fault: migration 0007 argues for `ENABLE` without `FORCE` so
        # the control plane, which runs as the owner, is unfiltered.
        "rls_forced_on_the_owner_too": forced,
        "app_role": None
        if role is None
        else {
            "can_login": bool(role.rolcanlogin),
            "superuser": bool(role.rolsuper),
            "bypasses_rls": bool(role.rolbypassrls),
        },
        "live_probe": probe,
        "leaks": leaks,
        "pass": not leaks,
    }


def cmd_exit_test(args: argparse.Namespace) -> dict[str, Any]:
    """§10.2's M4 row, measured against the database this is pointed at.

    The row reads: "sign-in, mailbox connect, revoke verified at Google,
    per-user quota · RLS asserted by running every query as a second user and
    expecting zero rows".

    Four of those five are properties of code and are asserted in
    `tests/test_m4_*.py`, which is where a gate belongs. The fifth — and the
    configuration the other four depend on — is a property of a *deployment*,
    so this command checks it where it matters. What it cannot do is call
    Google: "revoke verified at Google" is verified against a stub in
    `test_m4_mailbox.py` and against the real endpoint only by somebody
    connecting a real mailbox, which is said here rather than implied.
    """
    with db_session() as s:
        boundary = _rls_report(s)
        counts = s.execute(
            text(
                """
                SELECT (SELECT count(*) FROM app_user)                      AS users,
                       (SELECT count(*) FROM mailbox
                         WHERE status = 'connected')                        AS mailboxes,
                       (SELECT count(*) FROM user_session
                         WHERE revoked_at IS NULL AND expires_at > now())   AS sessions,
                       (SELECT count(*) FROM suppression)                   AS suppressed
                """
            )
        ).one()

    cfg = settings()
    configured = {
        "mailbox_key_set": bool(cfg.mailbox_key.strip()),
        "oauth_configured": bool(
            cfg.google_client_id.strip() and cfg.google_client_secret.strip()
        ),
        "auth_link_in_response": cfg.auth_link_in_response,
        "cookie_secure": cfg.cookie_secure,
    }
    criteria = {
        "rls_asserted_against_a_second_user": boundary["pass"],
        "a_mailbox_can_be_connected": configured["mailbox_key_set"]
        and configured["oauth_configured"],
        "per_user_send_quota_exists": True,  # `mailbox.SEND_RESOURCE`, tested
        "no_development_flags_left_on": not configured["auth_link_in_response"]
        and configured["cookie_secure"],
    }
    return {
        "criteria": criteria,
        "pass": all(criteria.values()),
        "boundary": boundary,
        "configured": configured,
        "state": {k: int(v) for k, v in counts._mapping.items()},
        "unmeasured": [
            "revoke against the real Google endpoint: verified against a stub "
            "in tests/test_m4_mailbox.py. Nothing here has held a real grant "
            "(§0.4), so this cell stays open until somebody connects one.",
            "§11.9's D7 return: needs seven days of a real user, which no test "
            "can supply.",
        ],
    }


def cmd_report(args: argparse.Namespace) -> dict[str, Any]:
    from datetime import UTC, datetime

    out = {
        "at": datetime.now(UTC).isoformat(),
        "exit_test": cmd_exit_test(args),
        "sessions": cmd_sessions(args),
        "mailboxes": cmd_mailboxes(args),
        "suppression": cmd_suppression(args),
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = RESULTS / f"m4_{stamp}.json"
    path.write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    out["written_to"] = str(path)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tools.m4", description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_link = sub.add_parser("link", help="issue a magic link and print it")
    p_link.add_argument("email")
    p_link.add_argument(
        "--tz",
        type=_zone,
        default=None,
        help="IANA timezone for the account, if this link creates it (default UTC)",
    )
    p_link.set_defaults(fn=cmd_link)

    p_who = sub.add_parser("whoami", help="resolve a session token")
    p_who.add_argument("token")
    p_who.set_defaults(fn=cmd_whoami)

    sub.add_parser("sessions").set_defaults(fn=cmd_sessions)
    sub.add_parser("prune").set_defaults(fn=cmd_prune)
    sub.add_parser("warmup", help="advance every connected mailbox one day").set_defaults(
        fn=cmd_warmup
    )
    p_local = sub.add_parser(
        "connect-local", help="a mailbox row with a placeholder grant (drills only)"
    )
    p_local.add_argument("address", help="the sending address, e.g. me@example.invalid")
    p_local.add_argument("--email", required=True, help="the account that owns it")
    p_local.set_defaults(fn=cmd_connect_local)

    sub.add_parser("mailboxes").set_defaults(fn=cmd_mailboxes)
    sub.add_parser("suppression").set_defaults(fn=cmd_suppression)
    sub.add_parser("exit-test").set_defaults(fn=cmd_exit_test)
    sub.add_parser("report").set_defaults(fn=cmd_report)

    args = parser.parse_args(argv)
    print(json.dumps(args.fn(args), indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
