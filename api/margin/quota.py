"""Shared quota accounting and the admission rule — §7.11.

Audit **B8** was four independent loops sharing hard free-tier quotas with no
coordination. One ledger fixes that, and §9.2 names the two constraints that
actually bind: **Groq tokens (2 % headroom) and SMTP volume (0 %)**.

The admission rule is one sentence: *a `generate` item is not claimed unless
the remaining token budget exceeds the worst-case draft cost.* The point is
that the queue drains to zero cleanly instead of failing halfway through a
batch, and that the status bar can report the remaining budget honestly.

`consume` is a single statement with the limit in its `WHERE`, so two workers
cannot both see room for the last call. Reserving before the work and refunding
after would be the greedier design; it is also how a crashed worker leaks
budget until the window rolls over, so metered calls are charged on return and
the worst case is counted up front by `admits`.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.config import settings
from margin.models import PLATFORM_SCOPE

#: Free-tier ceilings from §9.2, with the window each resets on.
#: `limit_val` lives in the row so it can be lowered without a deploy; these
#: are the defaults a row is created with.
LIMITS: Final[dict[str, tuple[int, str]]] = {
    "groq_tokens": (200_000, "day"),  # ~195k expected at 30 drafts — binding
    # Authenticated. See `GITHUB_API_ANONYMOUS` below: this value is only
    # reached when a `GITHUB_TOKEN` is configured, and `limit_for` decides.
    "github_api": (5_000, "hour"),
    "smtp_sends": (100, "day"),  # the warmup ceiling, §7.10 — binding
}

#: GitHub's ceiling for a client that sends no credentials. **Measured**, by
#: exhausting it twice in one afternoon during M2: 20 organisations' event
#: feeds at two requests each, plus a profile read per candidate founder, and
#: the API answers 403 for the rest of the hour.
#:
#: This constant exists because `LIMITS` held only the authenticated figure.
#: The consequence was not a wrong number in a table — it was that
#: `consume("github_api", 1)` never returned `False`, so the ledger admitted
#: every request and GitHub refused them instead. §7.11's budget control was
#: inert in front of the only rate-limited route in the system, and the
#: collector's "found: 0" was indistinguishable from "we were refused". The
#: route's own note now says which (`discover.collect_github`), and the ledger
#: now stops before GitHub has to.
GITHUB_API_ANONYMOUS: Final = 60

#: Politeness ceilings that are per *host*, so the resource name carries the
#: host and cannot be a key in `LIMITS`. doc 04: "Global
#: max_pages_per_host_per_day ceiling so a bug cannot become a hammer."
#:
#: One ledger, three scopes now instead of two (Appendix B note 2 said two):
#: a platform resource, a user resource, and a per-host politeness budget. The
#: admission rule does not change -- it is still `used + n <= limit_val` inside
#: the `UPDATE` -- which is the whole reason a third scope costs no new table
#: and no new race.
HOST_PREFIX: Final = "fetch_pages:"
HOST_PAGES_PER_DAY: Final = 20_000


def limit_for(resource: str) -> tuple[int, str]:
    """`(limit, window grain)` for a resource name.

    A function rather than a dict lookup because per-host resources are named
    at run time. A resource nobody recognises gets a limit of zero, which
    means it never admits -- the failure mode of an unknown resource is "no
    work happens and the tick says so", not "unmetered".
    """
    if resource.startswith(HOST_PREFIX):
        return HOST_PAGES_PER_DAY, "day"
    if resource == "github_api" and not _github_is_authenticated():
        return GITHUB_API_ANONYMOUS, LIMITS["github_api"][1]
    return LIMITS.get(resource, (0, "day"))


def _github_is_authenticated() -> bool:
    """Whether a `GITHUB_TOKEN` is configured.

    Swallows a configuration error on purpose. `limit_for` is called from
    inside `_ensure`, which every `consume` and `remaining` goes through, and a
    missing `DATABASE_URL` would otherwise turn an unrelated settings problem
    into a crash in the quota ledger. Unreadable settings mean no token, which
    gives the **lower** limit — the safe direction, and the one that cannot
    cause an over-spend.
    """
    try:
        return bool(settings().github_token.strip())
    except Exception:  # noqa: BLE001 - see the docstring
        return False


#: Worst-case metered cost of one item, by work kind. These are **budgets, not
#: measurements** — G13 is explicit that every timing and cost figure in the
#: blueprint is a budget until something measures it. `gate_result.duration_ms`
#: and `quota_ledger.used` are where the measurements will come from.
WORST_CASE: Final[dict[str, tuple[str, int]]] = {
    "generate": ("groq_tokens", 6_500),
    "send": ("smtp_sends", 1),
    "ingest": ("github_api", 1),
}


def window_start(resource: str, now: datetime | None = None) -> datetime:
    """The start of the window this resource resets on, in UTC.

    Groq and SMTP reset daily at UTC midnight (§9.8: "the queue resumes at the
    next UTC reset"), GitHub hourly.
    """
    now = (now or datetime.now(UTC)).astimezone(UTC)
    _, grain = limit_for(resource)
    if grain == "hour":
        return now.replace(minute=0, second=0, microsecond=0)
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


_ENSURE = text(
    """
    INSERT INTO quota_ledger (resource, user_scope, user_id, window_start, used, limit_val)
    VALUES (:resource, CAST(coalesce(:user_id, :platform) AS uuid), CAST(:user_id AS uuid), :window, 0, :limit_val)
    ON CONFLICT (resource, user_scope, window_start) DO UPDATE
       SET limit_val = least(quota_ledger.limit_val, EXCLUDED.limit_val)
    """
)
"""Create the window's row, and never let a stale ceiling stand above the real
one.

`DO NOTHING` was correct while a resource's limit was a constant: the first
caller in a window created the row and the row was right. It stopped being
correct when `limit_for` learned that `github_api` is 60 without a token and
5,000 with one, because a row created in a window that began before the token
was removed would keep admitting 5,000 requests for the rest of that hour.

`least`, not `EXCLUDED.limit_val`, because the column's documented purpose is
that an operator can lower a ceiling without a deploy. Overwriting it would
undo that decision; taking the lower of the two keeps an operator's reduction
*and* corrects a stale row downwards. The limit therefore only ever moves one
way inside a window, and a token newly added takes effect at the next window
rather than immediately — which is the safe direction, and the only one of the
two that cannot cause an over-spend against somebody else's rate limit."""

_REMAINING = text(
    """
    SELECT limit_val - used AS remaining FROM quota_ledger
    WHERE resource = :resource
      AND user_scope = CAST(coalesce(:user_id, :platform) AS uuid)
      AND window_start = :window
    """
)

#: The limit is in the WHERE clause, so the row either has room or the UPDATE
#: matches nothing. Two workers racing for the last token cannot both win.
_CONSUME = text(
    """
    UPDATE quota_ledger SET used = used + :n
    WHERE resource = :resource
      AND user_scope = CAST(coalesce(:user_id, :platform) AS uuid)
      AND window_start = :window
      AND used + :n <= limit_val
    RETURNING limit_val - used AS remaining
    """
)


def _ensure(session: Session, resource: str, user_id: str | None, window: datetime) -> None:
    limit_val = limit_for(resource)[0]
    session.execute(
        _ENSURE,
        {
            "resource": resource,
            "user_id": user_id,
            "platform": PLATFORM_SCOPE,
            "window": window,
            "limit_val": limit_val,
        },
    )


def remaining(session: Session, resource: str, *, user_id: str | None = None) -> int:
    window = window_start(resource)
    _ensure(session, resource, user_id, window)
    row = session.execute(
        _REMAINING,
        {
            "resource": resource,
            "user_id": user_id,
            "platform": PLATFORM_SCOPE,
            "window": window,
        },
    ).first()
    return 0 if row is None else int(row.remaining)


def consume(session: Session, resource: str, n: int, *, user_id: str | None = None) -> bool:
    """Charge `n` units. `False` means the window is exhausted; nothing charged."""
    if n < 0:
        raise ValueError("quota consumption is not negative")
    window = window_start(resource)
    _ensure(session, resource, user_id, window)
    row = session.execute(
        _CONSUME,
        {
            "resource": resource,
            "n": n,
            "user_id": user_id,
            "platform": PLATFORM_SCOPE,
            "window": window,
        },
    ).first()
    return row is not None


def set_limit(
    session: Session, resource: str, *, user_id: str | None, limit: int
) -> int:
    """Set one scope's ceiling for the current window, up or down.

    `_ensure` only ever moves a limit **downwards** inside a window, which is
    the right default for a platform resource whose real ceiling it discovers
    (a GitHub token added mid-hour must not raise the budget retroactively).
    A per-user send cap is the opposite case: §11.3's warmup ladder raises it
    on purpose, daily, and a user who connects a second mailbox has genuinely
    more capacity from that moment. So this is an explicit write rather than a
    change to `_ensure`'s `least()` — the two cases want opposite behaviour and
    conflating them would make the warmup ladder silently stop climbing.

    Bounded by `limit_for`'s platform figure: a user's ceiling is their
    mailboxes' capacity *or* the platform's cap, whichever is lower. §11.7's
    controls are per-recipient and per-domain and are global; this one is the
    per-user ceiling and must not exceed what the platform can honour.
    """
    if limit < 0:
        raise ValueError("a quota ceiling is not negative")
    bounded = min(limit, limit_for(resource)[0])
    window = window_start(resource)
    _ensure(session, resource, user_id, window)
    session.execute(
        text(
            """
            UPDATE quota_ledger SET limit_val = :limit
             WHERE resource = :resource
               AND user_scope = CAST(coalesce(:user_id, :platform) AS uuid)
               AND window_start = :window
            """
        ),
        {
            "resource": resource,
            "user_id": user_id,
            "platform": PLATFORM_SCOPE,
            "window": window,
            "limit": bounded,
        },
    )
    return bounded


def admits(session: Session, kind: str, *, user_id: str | None = None) -> bool:
    """§7.11's admission rule: may a worker claim an item of this kind at all?

    Unmetered kinds always admit. A metered kind admits only when the window
    still holds its worst case, which is why §9.8 can call "Groq exhausted
    mid-queue" expected rather than an incident.
    """
    metered = WORST_CASE.get(kind)
    if metered is None:
        return True
    resource, cost = metered
    scope = user_id if resource == "smtp_sends" else None
    return remaining(session, resource, user_id=scope) >= cost


def admissible_kinds(session: Session, kinds: list[str]) -> list[str]:
    """Filter a worker's kinds down to the ones the ledger will admit.

    Platform-scoped resources are checked here; a per-user resource (`send`)
    cannot be decided without knowing whose item it is, so it is checked again
    inside the handler. Both checks are needed: this one keeps the queue from
    claiming work it cannot finish, the second keeps a user from exceeding
    their own cap.
    """
    return [k for k in kinds if WORST_CASE.get(k, ("", 0))[0] == "smtp_sends" or admits(session, k)]


def snapshot(session: Session) -> dict[str, int]:
    """§9.3 dashboard number 4 — what is left in each platform window."""
    return {resource: remaining(session, resource) for resource in LIMITS}


def next_reset(resource: str, now: datetime | None = None) -> datetime:
    _, grain = limit_for(resource)
    start = window_start(resource, now)
    return start + (timedelta(hours=1) if grain == "hour" else timedelta(days=1))
