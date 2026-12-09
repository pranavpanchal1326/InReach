"""§11.3 — the mailbox. The section that decides whether the promise is true.

> This is the most consequential section in Part XI, because it decides whether
> the product's central promise is true. The promise is **the letter comes from
> you**. If it is not true, letters arrive from our domain, our reputation
> absorbs every complaint, sending stops being free, and the recipient sees
> infrastructure where a person should be.

§11.3's table, and where each row is implemented:

| Concern | Decision | Here |
|---|---|---|
| API or SMTP | **Gmail API**, not SMTP | `PROVIDERS`, and no password field anywhere |
| Scopes | `gmail.send` + `gmail.readonly`. **Never** `mail.google.com` | `SCOPES`, `reject_overbroad_scopes` |
| Token storage | encrypted at rest, libsodium secretbox | `margin.account.crypto` |
| Decryption | inside the send and poll paths only | `token_for`, which returns and keeps nothing |
| Logging | redaction filter drops anything token-shaped | `crypto.RedactingFilter` |
| Revocation | calls Google's revoke endpoint, *then* deletes the row | `revoke` |
| Ceiling | the account's own cap — ~500/day consumer | `warmup_cap`, and the quota ledger |

Three of these are worth more than a table row.

**Minimal scopes are a product decision, not pedantry.** §11.3: "A tool that
asks for full mailbox access to send three emails is one a thoughtful person
declines, and the consent screen tells them so in Google's words, not ours."
So `mail.google.com` is not merely absent from the list — `reject_overbroad_scopes`
refuses to store a grant that carries it, because the way that scope arrives in
a production system is somebody widening a constant to fix a bug.

**Revoke, then delete — and if the revoke fails, do not delete.** The order is
the whole of it. Deleting first leaves a live grant on the user's Google
account that this product can no longer see, which is the worst of both: they
believe they have disconnected and the token still works. So a failed revoke
leaves the row with `status = 'error'` and says so, and the user can try again.

**Warmup is per mailbox, and that correction is §11.3's own.** §7.10's ladder —
5/day rising to 100/day over three weeks — reads as though there is one sending
identity, which was true when there was one user. `mailbox.warmup_day` makes it
per-mailbox: every new user starts at 5 regardless of how long the platform has
been running, because the reputation being built is theirs. The ladder's numbers
are a **budget**, not a measurement (G13), and nothing in this repository has
sent a real message.

**What is not here.** The send path (M8) and the reply poll (M9). This module
stores the grant, keeps the ceiling honest, and hands out a decrypted token to
whoever has one of those jobs — it does not do them.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import secrets
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from typing import Any, Final, Protocol

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import quota
from margin.account import crypto

log = logging.getLogger("margin.account.mailbox")

#: `mailbox.provider`'s CHECK allows `gmail` and `smtp`. Only one is
#: implemented, and `smtp` stays in the schema because §11.3's own table
#: compares the two and a column that cannot express the rejected option
#: cannot express the decision either.
PROVIDERS: Final[frozenset[str]] = frozenset({"gmail"})

#: §11.3, exactly. `gmail.send` to send as the user; `gmail.readonly` to see
#: their replies (§11.4 polls `historyId`).
SCOPES: Final[tuple[str, ...]] = (
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.readonly",
)

#: Scopes that must never be stored, whatever asks for them. `mail.google.com`
#: is full mailbox access including delete.
FORBIDDEN_SCOPES: Final[tuple[str, ...]] = (
    "https://mail.google.com/",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.compose",
)

GOOGLE_AUTH_URL: Final = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL: Final = "https://oauth2.googleapis.com/token"  # noqa: S105 - a public endpoint URL, not a credential
GOOGLE_REVOKE_URL: Final = "https://oauth2.googleapis.com/revoke"

#: §7.10's ladder, per mailbox, as a step function of `warmup_day`.
#:
#: A **budget**, not a measurement: nothing in this repository has sent a real
#: message, and the shape is the conventional one — slow for the first days,
#: then doubling. The last entry is the ceiling the ladder climbs to; the
#: account's own cap (~500/day consumer Gmail, ~2,000 Workspace) sits above it
#: and is not ours to raise.
WARMUP_LADDER: Final[tuple[tuple[int, int], ...]] = (
    (1, 5),
    (4, 10),
    (8, 20),
    (12, 40),
    (16, 70),
    (21, 100),
)

#: The quota resource sends are charged against. Named `smtp_sends` because
#: `quota.WORST_CASE` already maps the `send` work kind to it; §11.3's
#: correction 2 is that it is **per user** rather than global, which
#: `quota.consume(..., user_id=...)` already supports and nothing was using.
SEND_RESOURCE: Final = "smtp_sends"

#: Seconds. A revoke that hangs must not hold a request open; the user's own
#: expectation is that disconnecting is immediate.
HTTP_TIMEOUT: Final = 10.0


def warmup_cap(day: int) -> int:
    """The daily cap on `warmup_day`. Monotone, and clamped at both ends."""
    cap = WARMUP_LADDER[0][1]
    for start, value in WARMUP_LADDER:
        if day >= start:
            cap = value
    return cap


def reject_overbroad_scopes(scopes: list[str] | tuple[str, ...]) -> None:
    """Refuse a grant this product has no business holding.

    Raised rather than filtered. Dropping the scope from the list we store
    would leave the *grant* at Google exactly as broad as it was, and a
    database that understates what the product can do is worse than one that
    admits it.
    """
    wrong = sorted(set(scopes) & set(FORBIDDEN_SCOPES))
    if wrong:
        raise PermissionError(
            f"refusing to store an over-broad grant: {wrong}. §11.3 is "
            f"`gmail.send` + `gmail.readonly`, never `mail.google.com`."
        )


class TokenExchange(Protocol):
    """Google's half of the OAuth dance, behind a protocol.

    A protocol rather than a direct call because §13's rule is "fake the
    network, never the database": the test suite drives a stub, and the real
    implementation is twenty lines that nothing else depends on.
    """

    def exchange(self, code: str, redirect_uri: str) -> dict[str, Any]: ...

    def revoke(self, refresh_token: str) -> None: ...


class GoogleOAuth:
    """The real one. `urllib`, because this is one POST and not a crawl.

    `margin.ingest.fetch` is deliberately not used: that module enforces
    robots.txt, a crawl delay and a per-host page budget, all of which are
    correct for reading somebody's careers page and meaningless for an
    authenticated API call the user has just consented to.
    """

    def __init__(self, client_id: str, client_secret: str) -> None:
        self.client_id = client_id
        self.client_secret = client_secret

    def _post(self, url: str, form: dict[str, str]) -> dict[str, Any]:
        body = urllib.parse.urlencode(form).encode()
        request = urllib.request.Request(  # noqa: S310 - a constant https URL
            url,
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:  # noqa: S310
            raw = response.read().decode()
        return json.loads(raw) if raw.strip().startswith("{") else {}

    def exchange(self, code: str, redirect_uri: str) -> dict[str, Any]:
        return self._post(
            GOOGLE_TOKEN_URL,
            {
                "code": code,
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )

    def revoke(self, refresh_token: str) -> None:
        try:
            self._post(GOOGLE_REVOKE_URL, {"token": refresh_token})
        except urllib.error.HTTPError as exc:
            # Google answers 400 `invalid_token` for a grant that is already
            # gone. That is the desired end state, not a failure: the point of
            # the call is that no live grant remains.
            if exc.code == 400:
                log.info("revoke: grant was already invalid")
                return
            raise


def provider() -> TokenExchange:
    """The configured exchange, or a clear refusal.

    §0.4: no keys in the repository. With no client credentials the OAuth
    routes report themselves unconfigured — the same shape as `mca` with no
    `DATA_GOV_API_KEY` — rather than failing somewhere deeper with a less
    useful message.
    """
    from margin.config import settings

    cfg = settings()
    if not (cfg.google_client_id.strip() and cfg.google_client_secret.strip()):
        raise RuntimeError(
            "GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET are not set, so a Gmail "
            "mailbox cannot be connected (§11.3). Every other route is "
            "unaffected."
        )
    return GoogleOAuth(cfg.google_client_id.strip(), cfg.google_client_secret.strip())


def consent_url(*, redirect_uri: str, state: str | None = None) -> dict[str, str]:
    """Where to send the user, and the `state` to check when they come back.

    `access_type=offline` is what produces a refresh token at all;
    `prompt=consent` forces the consent screen so the user sees the two scopes
    in Google's words (§11.3) rather than being silently re-granted an old,
    possibly broader, authorisation.
    """
    from margin.config import settings

    cfg = settings()
    if not cfg.google_client_id.strip():
        raise RuntimeError("GOOGLE_CLIENT_ID is not set (§11.3)")
    token = state or secrets.token_urlsafe(16)
    query = urllib.parse.urlencode(
        {
            "client_id": cfg.google_client_id.strip(),
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(SCOPES),
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "false",
            "state": token,
        }
    )
    return {"url": f"{GOOGLE_AUTH_URL}?{query}", "state": token}


@dataclasses.dataclass(frozen=True, slots=True)
class Connected:
    mailbox_id: str
    address: str
    scopes: tuple[str, ...]
    daily_cap: int
    warmup_day: int


def connect(
    session: Session,
    *,
    user_id: str,
    address: str,
    refresh_token: str,
    scopes: list[str] | tuple[str, ...] = SCOPES,
    display_name: str | None = None,
    provider_name: str = "gmail",
) -> Connected:
    """Store a grant. The refresh token never touches the database in plaintext.

    Reconnecting the same address is an update rather than a second row —
    `uq_mailbox_user_id` says so — and it **resets the warmup day to 1**. That
    is deliberate: a reconnect is usually a new grant on a mailbox whose
    reputation this product knows nothing about (a different account, or one
    that was disconnected because something went wrong), and starting at 5 a
    day costs a week where guessing wrong costs a sending identity.
    """
    if provider_name not in PROVIDERS:
        raise ValueError(f"{provider_name!r} is not implemented; §11.3 is the Gmail API")
    reject_overbroad_scopes(scopes)
    if not refresh_token:
        raise ValueError("a mailbox with no refresh token cannot send or poll")

    ciphertext, nonce = crypto.seal(refresh_token)
    cap = warmup_cap(1)
    row = session.execute(
        text(
            """
            INSERT INTO mailbox (user_id, provider, address, display_name,
                                 refresh_token, token_nonce, scopes, status,
                                 daily_cap, warmup_day)
            VALUES (CAST(:user_id AS uuid), :provider, :address, :display_name,
                    :token, :nonce, CAST(:scopes AS text[]), 'connected', :cap, 1)
            ON CONFLICT (user_id, provider, address) DO UPDATE
               SET refresh_token = EXCLUDED.refresh_token,
                   token_nonce   = EXCLUDED.token_nonce,
                   scopes        = EXCLUDED.scopes,
                   display_name  = coalesce(EXCLUDED.display_name, mailbox.display_name),
                   status        = 'connected',
                   daily_cap     = EXCLUDED.daily_cap,
                   warmup_day    = 1,
                   history_id    = NULL
            RETURNING mailbox_id, address, scopes, daily_cap, warmup_day
            """
        ),
        {
            "user_id": user_id,
            "provider": provider_name,
            "address": address.strip().lower(),
            "display_name": display_name,
            "token": ciphertext,
            "nonce": nonce,
            "scopes": list(scopes),
            "cap": cap,
        },
    ).one()

    # §11.3 correction 2: sends are a user resource. Left global, one heavy
    # user starves everyone and the starvation is invisible.
    _apply_send_ceiling(session, user_id)

    session.execute(
        text(
            "INSERT INTO audit_log (user_id, actor, action, subject) "
            "VALUES (CAST(:u AS uuid), :actor, 'mailbox_connect', :subject)"
        ),
        {"u": user_id, "actor": address.strip().lower(), "subject": str(row.mailbox_id)},
    )
    log.info(
        "mailbox connected",
        extra={"mailbox_id": str(row.mailbox_id), "scopes": list(row.scopes)},
    )
    return Connected(
        mailbox_id=str(row.mailbox_id),
        address=str(row.address),
        scopes=tuple(row.scopes),
        daily_cap=int(row.daily_cap),
        warmup_day=int(row.warmup_day),
    )


def _apply_send_ceiling(session: Session, user_id: str) -> int:
    """Set this user's send ceiling to the sum of their mailboxes' caps.

    The sum, because a user with two connected mailboxes genuinely can send
    from both, and a ceiling lower than the warmup ladder would make the
    ladder's last step unreachable. Still bounded by `quota.LIMITS`' global
    figure through `quota.set_limit`, which is where the platform's own cap
    lives.
    """
    total = int(
        session.execute(
            text(
                "SELECT coalesce(sum(daily_cap), 0) FROM mailbox "
                " WHERE user_id = CAST(:u AS uuid) AND status = 'connected'"
            ),
            {"u": user_id},
        ).scalar_one()
    )
    quota.set_limit(session, SEND_RESOURCE, user_id=user_id, limit=total)
    return total


def sends_remaining(session: Session, user_id: str) -> int:
    """What this user may still send today. `0` with no mailbox connected.

    `quota.remaining` alone is the wrong answer here, and the reason is worth
    stating because the figure ends up on a screen. `quota._ensure` creates a
    missing scope row at the resource's *platform* limit, which is right for a
    resource the control plane discovers its own ceiling for and wrong for
    this one: a user who has connected nothing would be told they have the
    platform's whole daily budget available, which is the exact failure `/me`'s
    docstring names — "a status bar that showed the platform's remaining budget
    would tell a user they have 100 sends left while their own warmup ladder
    allows five".

    So the ladder decides. No connected mailbox means no sending identity,
    which means zero, and `_apply_send_ceiling` has written the real number
    for every user who has one.
    """
    connected = int(
        session.execute(
            text(
                "SELECT count(*) FROM mailbox "
                " WHERE user_id = CAST(:u AS uuid) AND status = 'connected'"
            ),
            {"u": user_id},
        ).scalar_one()
    )
    if connected == 0:
        return 0
    return quota.remaining(session, SEND_RESOURCE, user_id=user_id)


def advance_warmup(session: Session, *, now: datetime | None = None) -> dict[str, Any]:
    """Move every connected mailbox one day up the ladder. Nightly.

    Idempotent within a day through `last_polled_at`? No — deliberately not.
    That column is §11.4's reply cursor and overloading it would couple the
    warmup to the poll. Idempotency comes from the caller instead: the
    retention cadence runs once a night and this is called from it, so a
    second call in the same night advances a second day. That is a real
    limitation and the honest place for it is here, where the alternative is a
    column nobody else needs; a double-advance costs one day of warmup, and
    `tools/m4.py warmup` prints what it did.
    """
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    rows = session.execute(
        text(
            """
            UPDATE mailbox
               SET warmup_day = least(warmup_day + 1, :ceiling_day)
             WHERE status = 'connected'
            RETURNING mailbox_id, user_id, warmup_day
            """
        ),
        {"ceiling_day": WARMUP_LADDER[-1][0]},
    ).all()
    moved = 0
    for row in rows:
        cap = warmup_cap(int(row.warmup_day))
        session.execute(
            text("UPDATE mailbox SET daily_cap = :cap WHERE mailbox_id = CAST(:m AS uuid)"),
            {"cap": cap, "m": str(row.mailbox_id)},
        )
        moved += 1
    for user_id in {str(r.user_id) for r in rows}:
        _apply_send_ceiling(session, user_id)
    return {"mailboxes": moved, "at": moment.isoformat()}


def token_for(session: Session, mailbox_id: str) -> str:
    """The decrypted refresh token, for the send and poll paths only (§11.3).

    Returns it and keeps nothing. There is no cache here on purpose; the cost
    is one secretbox open per send, which is microseconds, and the benefit is
    that a heap dump of this process contains at most one token at a time.
    """
    row = session.execute(
        text(
            "SELECT refresh_token, token_nonce, status FROM mailbox "
            " WHERE mailbox_id = CAST(:m AS uuid)"
        ),
        {"m": mailbox_id},
    ).first()
    if row is None:
        raise LookupError(f"no mailbox {mailbox_id}")
    if row.refresh_token is None:
        raise RuntimeError(f"mailbox {mailbox_id} holds no grant (status={row.status})")
    return crypto.open_(row.refresh_token, row.token_nonce)


@dataclasses.dataclass(frozen=True, slots=True)
class Revoked:
    mailbox_id: str
    revoked_at_provider: bool
    #: Whether the database now holds no credential for this mailbox. This is
    #: the field a caller should check: `row_deleted` is about bookkeeping,
    #: this one is about whether a secret is still stored.
    grant_destroyed: bool
    row_deleted: bool
    detail: str


def revoke(
    session: Session,
    mailbox_id: str,
    *,
    exchange: TokenExchange | None = None,
    actor: str = "system",
) -> Revoked:
    """§11.3: call the provider's revoke endpoint, **then** delete the row.

    A provider failure leaves the row in `status = 'error'` and deletes
    nothing. See the module docstring: deleting first would leave a live grant
    this product can no longer see, which is strictly worse than an error the
    user can retry.
    """
    row = session.execute(
        text(
            "SELECT user_id, address, refresh_token, token_nonce FROM mailbox "
            " WHERE mailbox_id = CAST(:m AS uuid)"
        ),
        {"m": mailbox_id},
    ).first()
    if row is None:
        raise LookupError(f"no mailbox {mailbox_id}")

    at_provider = False
    detail = "no grant was stored, so there was nothing to revoke"
    if row.refresh_token is not None:
        client = exchange or provider()
        try:
            client.revoke(crypto.open_(row.refresh_token, row.token_nonce))
            at_provider = True
            detail = "revoked at the provider, then deleted locally"
        except Exception as exc:  # noqa: BLE001 - every failure has one answer
            session.execute(
                text(
                    "UPDATE mailbox SET status = 'error' WHERE mailbox_id = CAST(:m AS uuid)"
                ),
                {"m": mailbox_id},
            )
            session.execute(
                text(
                    "INSERT INTO audit_log (user_id, actor, action, subject) "
                    "VALUES (CAST(:u AS uuid), :actor, 'mailbox_revoke', :subject)"
                ),
                {
                    "u": str(row.user_id),
                    "actor": actor,
                    "subject": f"{mailbox_id}:provider_refused",
                },
            )
            log.warning(
                "revoke refused at provider; row kept",
                extra={"mailbox_id": mailbox_id, "error": type(exc).__name__},
            )
            return Revoked(
                mailbox_id=mailbox_id,
                revoked_at_provider=False,
                # Deliberately kept: the grant is still live at the provider,
                # and a database that had forgotten the token could not retry
                # the revoke. See the module docstring.
                grant_destroyed=False,
                row_deleted=False,
                detail=(
                    f"the provider refused the revoke ({type(exc).__name__}); the "
                    "grant is still live and the row was kept so it can be "
                    "retried (§11.3)"
                ),
            )

    # The grant goes unconditionally. This is the part that matters: after this
    # statement the database holds no credential for this mailbox, and the
    # CHECK pairing `refresh_token` with `token_nonce` means it cannot hold
    # half of one.
    session.execute(
        text(
            "UPDATE mailbox SET refresh_token = NULL, token_nonce = NULL, "
            "       status = 'revoked' WHERE mailbox_id = CAST(:m AS uuid)"
        ),
        {"m": mailbox_id},
    )

    # The row goes only if nothing refers to it. §11.3 says "delete locally",
    # and for a mailbox that has never sent anything that is exactly what
    # happens. But `outbox.mailbox_id` is a plain foreign key, and
    # deliberately so: §11.8's forensics are "which mailbox sent this
    # message", and a sent message whose sending identity has been deleted is
    # a record that cannot answer the one question it exists to answer.
    #
    # So a mailbox that has sent is kept as a tombstone — revoked, holding no
    # token — rather than deleted. The alternative readings are both worse:
    # `ON DELETE CASCADE` would make disconnecting a mailbox silently erase
    # the user's own sending history, and `SET NULL` would leave messages
    # attributed to nothing. Reconnecting the same address updates this row
    # (`uq_mailbox_user_id`), so the tombstone is also the thing a reconnect
    # revives, and `warmup_day` restarts at 1 either way.
    sent_from_it = int(
        session.execute(
            text("SELECT count(*) FROM outbox WHERE mailbox_id = CAST(:m AS uuid)"),
            {"m": mailbox_id},
        ).scalar_one()
    )
    if sent_from_it == 0:
        session.execute(
            text("DELETE FROM mailbox WHERE mailbox_id = CAST(:m AS uuid)"),
            {"m": mailbox_id},
        )
    else:
        detail = (
            f"{detail.replace('then deleted locally', 'and the grant destroyed')}; "
            f"the row is kept because {sent_from_it} sent message(s) name it as "
            "their sending mailbox (§11.8)"
        )
    _apply_send_ceiling(session, str(row.user_id))
    session.execute(
        text(
            "INSERT INTO audit_log (user_id, actor, action, subject) "
            "VALUES (CAST(:u AS uuid), :actor, 'mailbox_revoke', :subject)"
        ),
        {"u": str(row.user_id), "actor": actor, "subject": mailbox_id},
    )
    return Revoked(
        mailbox_id=mailbox_id,
        revoked_at_provider=at_provider,
        grant_destroyed=True,
        row_deleted=sent_from_it == 0,
        detail=detail,
    )


def listing(session: Session, user_id: str) -> list[dict[str, Any]]:
    """`GET /me`'s mailbox block. No token, encrypted or otherwise."""
    rows = session.execute(
        text(
            """
            SELECT mailbox_id, provider, address, display_name, scopes, status,
                   daily_cap, warmup_day, history_id, last_polled_at,
                   refresh_token IS NOT NULL AS holds_grant
              FROM mailbox WHERE user_id = CAST(:u AS uuid)
             ORDER BY address
            """
        ),
        {"u": user_id},
    ).all()
    return [
        {
            "mailbox_id": str(r.mailbox_id),
            "provider": r.provider,
            "address": r.address,
            "display_name": r.display_name,
            "scopes": list(r.scopes),
            "status": r.status,
            "daily_cap": int(r.daily_cap),
            "warmup_day": int(r.warmup_day),
            "holds_grant": bool(r.holds_grant),
            "history_id": None if r.history_id is None else int(r.history_id),
            "last_polled_at": r.last_polled_at,
        }
        for r in rows
    ]
