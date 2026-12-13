"""§11.2 — magic link only, and sessions that can be ended.

> **Magic link only.** No password is chosen, stored, hashed, reset or leaked,
> and the entire credential-handling surface of the product disappears. For a
> product whose users are students signing up once, a password is pure
> liability.

That decision is kept in full. What changed is *who runs it* — ADR-0005 — and
the properties are the ones §11.2 asked Supabase for:

- **Nothing reversible is stored.** `login_token` and `user_session` hold
  `sha256` of a token that exists exactly once, in the link. A database dump
  yields no usable credential.
- **Single use, enforced in SQL.** `consume` is one `UPDATE … WHERE
  consumed_at IS NULL AND expires_at > now() RETURNING`, so two requests
  racing on one link cannot both win and a replay after expiry cannot win at
  all. Doing that check in Python would be a read-then-write race.
- **Constant-time comparison is not needed and not used, deliberately.** The
  lookup is by the token's *hash*, which is the primary key, so there is no
  comparison to time: an attacker who can measure the query cannot learn a
  prefix of the token from it. This is the same reason `/tick` uses
  `compare_digest` and this does not — there, a secret is compared; here, a
  hash is looked up.
- **Sign-in is also sign-up.** §5.0 is built around a populated first list
  within 90 s of signup, which cannot include a separate registration step.
  A link to an unknown address creates the user on consumption, not on
  request — otherwise anybody could create rows by typing addresses.

**The link is returned, never sent, until §0.4 says otherwise.** `SEND_ENABLED`
is false by default and "no emails to real founders" is a control rather than a
policy; a sign-in link to the user's own address is not a founder, but the mail
path does not exist until M8, and inventing a second one here would be a second
send path to audit. So `request_link` returns the token to its caller, the
route logs that a link was issued and never logs the token itself (§9.5's
redaction filter covers the case where somebody does), and M8 wires the real
delivery. `tools/m4.py link` is how an operator gets one in the meantime.

**Timezone is load-bearing and arrives here.** §11.6: "A send window of 9–18 is
meaningless without knowing whose 9." `app_user.timezone` is set at creation
from what the caller supplies, validated against the IANA database rather than
accepted as a string, because an invalid zone fails at send time — days later,
in a scheduler, for one user.
"""

from __future__ import annotations

import dataclasses
import hashlib
import logging
import secrets
import zoneinfo
from datetime import UTC, datetime, timedelta
from typing import Any, Final
from urllib.parse import urlencode

from sqlalchemy import text
from sqlalchemy.orm import Session

log = logging.getLogger("margin.account.auth")

#: How long a magic link is good for. Fifteen minutes is the shortest window
#: that survives a slow mail hop and a user who switches to their phone; an
#: hour is long enough for a forwarded mailbox to be a real exposure.
LINK_TTL: Final = timedelta(minutes=15)

#: §11.2: "Sessions are Supabase JWTs, short-lived, refreshed in an httpOnly
#: cookie." Ours are opaque and server-side, which is strictly easier to
#: revoke — the trade is a database read per request, and this product's read
#: path already touches Postgres for every page.
SESSION_TTL: Final = timedelta(days=14)

#: 32 bytes of `token_urlsafe` is 256 bits. The token is the entire credential,
#: so it is sized as one rather than as an identifier.
TOKEN_BYTES: Final = 32

#: Links outstanding per address. §11.7's posture applied to sign-in: an
#: unauthenticated route that creates a row per request is an unauthenticated
#: route that fills a table.
MAX_OUTSTANDING_LINKS: Final = 5


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def normalise_email(email: str) -> str:
    """Lower-cased and trimmed, and nothing else.

    Deliberately *not* dot-stripping or `+tag`-stripping, even for Gmail. Two
    addresses that the receiving server treats as different are different here
    too; "helpfully" canonicalising them is how one person's sign-in link
    arrives at another person's mailbox.
    """
    return (email or "").strip().lower()


def valid_email(email: str) -> bool:
    """One `@`, something either side, no whitespace. Not a grammar.

    RFC 5322 in a regex is famously wrong in both directions, and the only
    authority on whether an address exists is the server that accepts mail for
    it (M2 measured exactly that). This rejects the typos that would otherwise
    create unreachable rows and leaves the rest to delivery.
    """
    at = email.count("@")
    if at != 1 or any(c.isspace() for c in email):
        return False
    local, _, domain = email.partition("@")
    return bool(local) and "." in domain and not domain.startswith(".")


def valid_timezone(zone: str) -> bool:
    try:
        zoneinfo.ZoneInfo(zone)
    except Exception:  # noqa: BLE001 - any failure is the same answer
        return False
    return True


@dataclasses.dataclass(frozen=True, slots=True)
class Link:
    """A magic link's token, and nothing derived from it.

    The token is returned exactly once and is never stored in this form. The
    route that receives it puts it in a URL; nothing logs it.
    """

    token: str
    email: str
    expires_at: datetime


def callback_url(base: str, token: str, timezone: str | None = None) -> str:
    """Where a sign-in link resolves, carrying the zone a new account starts in.

    `consume_link` has always taken a timezone for the account it creates, and
    no link this product issued ever carried one, so every account began in
    UTC: a person in India had a send window five and a half hours from the
    one they set until they found the setting (§11.6's "whose 9"). The browser
    that asks for the link knows its zone, and this is how it reaches the
    callback.

    `tz` is added only when it names a zone. It is a hint about a default, so
    one that does not resolve leaves the account in UTC, where Settings shows
    it, rather than minting a link the callback would refuse. It is not signed
    and needs no signature: it chooses nothing but the starting zone of an
    account the link's own holder is creating, and an existing account keeps
    its zone whatever the link says.
    """
    query = {"token": token}
    if timezone and valid_timezone(timezone):
        query["tz"] = timezone
    return f"{base.rstrip('/')}/auth/callback?{urlencode(query)}"


def request_link(session: Session, email: str, *, now: datetime | None = None) -> Link:
    """Issue a sign-in link. Does **not** create a user.

    The address is not checked against `app_user` and the result does not say
    whether it is known, because this route is unauthenticated: an endpoint
    that answers "that address has no account" differently from "sent" is an
    account-enumeration oracle, and §11.10's privacy policy would then be
    describing a product that leaks its own user list.
    """
    address = normalise_email(email)
    if not valid_email(address):
        raise ValueError("that is not an email address")
    moment = (now or datetime.now(UTC)).astimezone(UTC)

    outstanding: int = session.execute(
        text(
            "SELECT count(*) FROM login_token "
            " WHERE email = :e AND consumed_at IS NULL AND expires_at > :now"
        ),
        {"e": address, "now": moment},
    ).scalar_one()
    if int(outstanding) >= MAX_OUTSTANDING_LINKS:
        raise PermissionError("too many sign-in links outstanding for that address")

    token = secrets.token_urlsafe(TOKEN_BYTES)
    expires = moment + LINK_TTL
    session.execute(
        text(
            "INSERT INTO login_token (token_sha256, email, created_at, expires_at) "
            "VALUES (:h, :e, :now, :exp)"
        ),
        {"h": _hash(token), "e": address, "now": moment, "exp": expires},
    )
    # The address is logged; the token never is. §9.5's filter is the backstop,
    # not the plan.
    log.info("sign-in link issued", extra={"email_domain": address.rpartition("@")[2]})
    return Link(token=token, email=address, expires_at=expires)


@dataclasses.dataclass(frozen=True, slots=True)
class SignedIn:
    user_id: str
    email: str
    role: str
    timezone: str
    session_token: str
    expires_at: datetime
    created_user: bool


def consume_link(
    session: Session,
    token: str,
    *,
    timezone: str = "UTC",
    now: datetime | None = None,
) -> SignedIn:
    """Spend a link and open a session. Creates the user on first sign-in.

    The `UPDATE … RETURNING` is the whole concurrency argument: a link is
    marked consumed and read in one statement, so the second of two
    simultaneous requests gets no row.
    """
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    row = session.execute(
        text(
            """
            UPDATE login_token
               SET consumed_at = :now
             WHERE token_sha256 = :h
               AND consumed_at IS NULL
               AND expires_at > :now
            RETURNING email
            """
        ),
        {"h": _hash(token or ""), "now": moment},
    ).first()
    if row is None:
        raise PermissionError("that sign-in link is not valid")
    email = row.email

    if not valid_timezone(timezone):
        raise ValueError(f"{timezone!r} is not an IANA timezone (§11.6)")

    user = session.execute(
        text(
            "SELECT user_id, role, timezone FROM app_user "
            " WHERE email = :e AND deleted_at IS NULL"
        ),
        {"e": email},
    ).first()
    created = False
    if user is None:
        user = session.execute(
            text(
                "INSERT INTO app_user (email, timezone) VALUES (:e, :tz) "
                "RETURNING user_id, role, timezone"
            ),
            {"e": email, "tz": timezone},
        ).one()
        created = True
        # §11.6's settings row is created with the user rather than lazily, so
        # that "the user has no settings" is never a state the send path has to
        # handle. Defaults are the schema's.
        session.execute(
            text("INSERT INTO user_setting (user_id) VALUES (:u) ON CONFLICT DO NOTHING"),
            {"u": str(user.user_id)},
        )

    token_value, expires = _open_session(session, str(user.user_id), moment)
    session.execute(
        text(
            "INSERT INTO audit_log (user_id, actor, action, subject) "
            "VALUES (CAST(:u AS uuid), :actor, 'login', :subject)"
        ),
        {
            "u": str(user.user_id),
            "actor": email,
            # The *hash* of the session, so an audit row can be tied to a
            # session without being a way to resume one.
            "subject": f"session:{_hash(token_value)[:16]}",
        },
    )
    return SignedIn(
        user_id=str(user.user_id),
        email=email,
        role=str(user.role),
        timezone=str(user.timezone),
        session_token=token_value,
        expires_at=expires,
        created_user=created,
    )


def _open_session(
    session: Session, user_id: str, now: datetime
) -> tuple[str, datetime]:
    token = secrets.token_urlsafe(TOKEN_BYTES)
    expires = now + SESSION_TTL
    session.execute(
        text(
            "INSERT INTO user_session (session_sha256, user_id, created_at, expires_at) "
            "VALUES (:h, CAST(:u AS uuid), :now, :exp)"
        ),
        {"h": _hash(token), "u": user_id, "now": now, "exp": expires},
    )
    return token, expires


@dataclasses.dataclass(frozen=True, slots=True)
class Principal:
    """Who is making a request. The only thing `as_user` needs."""

    user_id: str
    email: str
    role: str
    timezone: str


def authenticate(
    session: Session, session_token: str | None, *, now: datetime | None = None
) -> Principal | None:
    """Resolve a session token, or `None`.

    Touches `last_seen_at` on success, which is the one write on the read path.
    It is worth it: §11.9's retention metric is D7 return, and "when was this
    session last used" is the cheapest honest source for it. A deleted user's
    session resolves to `None` even before the `CASCADE` removes the row,
    because `deleted_at` is set first and the join checks it.
    """
    if not session_token:
        return None
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    row = session.execute(
        text(
            """
            UPDATE user_session s
               SET last_seen_at = :now
              FROM app_user u
             WHERE s.session_sha256 = :h
               AND s.revoked_at IS NULL
               AND s.expires_at > :now
               AND u.user_id = s.user_id
               AND u.deleted_at IS NULL
            RETURNING u.user_id, u.email, u.role, u.timezone
            """
        ),
        {"h": _hash(session_token), "now": moment},
    ).first()
    if row is None:
        return None
    return Principal(
        user_id=str(row.user_id),
        email=str(row.email),
        role=str(row.role),
        timezone=str(row.timezone),
    )


def revoke_session(session: Session, session_token: str, *, now: datetime | None = None) -> bool:
    """End one session. Revoked, not deleted — see `models.UserSession`."""
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    row = session.execute(
        text(
            "UPDATE user_session SET revoked_at = :now "
            " WHERE session_sha256 = :h AND revoked_at IS NULL RETURNING user_id"
        ),
        {"h": _hash(session_token or ""), "now": moment},
    ).first()
    return row is not None


def revoke_all_sessions(session: Session, user_id: str, *, now: datetime | None = None) -> int:
    """End every session a user has. `DELETE /me` and a stolen-laptop button.

    Note for whoever adds the second: this does not go through `as_user`,
    because `DELETE /me` runs after the user's own row is already being torn
    down. The caller is responsible for having authenticated them.
    """
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    return len(
        session.execute(
            text(
                "UPDATE user_session SET revoked_at = :now "
                " WHERE user_id = CAST(:u AS uuid) AND revoked_at IS NULL "
                "RETURNING session_sha256"
            ),
            {"u": user_id, "now": moment},
        ).all()
    )


def prune(session: Session, *, now: datetime | None = None) -> dict[str, int]:
    """Delete spent and expired credentials. Called by the retention job.

    §9.7's principle is that nothing is kept past its purpose. A consumed
    magic link has no purpose at all — it cannot be replayed, so keeping it is
    a list of who signed in and when, held in a table whose only job was to be
    spent once. Sessions are kept until expiry plus the window below, because
    "this session ended at 14:02" is forensics (§11.8) while a year-old
    expired session is a row about nothing.
    """
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    links = session.execute(
        text(
            "DELETE FROM login_token WHERE consumed_at IS NOT NULL OR expires_at < :now "
            "RETURNING token_sha256"
        ),
        {"now": moment},
    ).all()
    sessions = session.execute(
        text(
            "DELETE FROM user_session WHERE expires_at < :cut RETURNING session_sha256"
        ),
        {"cut": moment - timedelta(days=30)},
    ).all()
    return {"login_tokens_deleted": len(links), "sessions_deleted": len(sessions)}


def describe(session: Session, principal: Principal) -> dict[str, Any]:
    """`GET /me`'s body, minus the parts other modules own."""
    settings_row = session.execute(
        text(
            "SELECT send_days, send_window, daily_target, signature, never_mention "
            "  FROM user_setting WHERE user_id = CAST(:u AS uuid)"
        ),
        {"u": principal.user_id},
    ).first()
    sessions: int = session.execute(
        text(
            "SELECT count(*) FROM user_session "
            " WHERE user_id = CAST(:u AS uuid) AND revoked_at IS NULL AND expires_at > now()"
        ),
        {"u": principal.user_id},
    ).scalar_one()
    return {
        "user_id": principal.user_id,
        "email": principal.email,
        "role": principal.role,
        "timezone": principal.timezone,
        "settings": None
        if settings_row is None
        else {
            "send_days": list(settings_row.send_days),
            "send_window": settings_row.send_window,
            "daily_target": int(settings_row.daily_target),
            "signature": settings_row.signature,
            "never_mention": list(settings_row.never_mention),
        },
        "active_sessions": int(sessions),
    }
