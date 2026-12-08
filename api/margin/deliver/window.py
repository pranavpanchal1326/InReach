"""When a letter may leave — §11.6's two clocks.

> **Timezone is load-bearing and was absent.** A send window of 9–18 is
> meaningless without knowing whose 9. `app_user.timezone` is IANA, scheduling
> is UTC, rendering is local. The *recipient's* zone matters too — derived from
> `company.hq_city` — because a letter landing at 04:00 reads as automation no
> matter how good the prose is, and that single detail undoes the entire
> provenance argument.

Two windows, and they are different kinds of thing:

- **the sender's**, `user_setting.send_days` and `send_window`, in
  `app_user.timezone`. This is a preference. A user who sets 09:00–17:00
  Monday to Friday has said when *they* want letters going out in their name,
  and the only honest reading of that is their local time.
- **the recipient's**, `company.hq_timezone`, as a floor and a ceiling rather
  than a preference. Nobody set it and nobody can; it is the product refusing
  to make its user look like a machine.

`company.hq_timezone` is the column (§11.6's prose says `hq_city`, and
migration 0001 resolved the city to a zone — the comment on
`models.Company.hq_timezone` records that). An unknown zone **does not block**:
the honest default is to apply the sender's window alone and say in the result
that the recipient's was unknown, because refusing to write to a company whose
city this corpus has not learned would silently narrow the list to the
well-documented half of it.

Nothing here raises. A send outside the window is deferred, never failed, and
`next_open` is what the caller schedules `outbox.not_before` from. A rate limit
that threw would turn "not yet" into "never" after `MAX_ATTEMPTS`.
"""

from __future__ import annotations

import dataclasses
import logging
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

log = logging.getLogger("margin.deliver.window")

#: The recipient-side floor and ceiling, in the recipient's local time. Not a
#: setting: §11.6's argument is about what a 04:00 arrival *reads* as, and that
#: does not vary by user. Wider than a typical office day on purpose — this is
#: the "not the middle of the night" rule, not a second preference.
RECIPIENT_EARLIEST: Final = time(8, 0)
RECIPIENT_LATEST: Final = time(20, 0)

#: `user_setting.send_days` is ISO weekday numbers, 1 = Monday (migration
#: 0001's default is `{1,2,3,4,5}`).
_DEFAULT_DAYS: Final[tuple[int, ...]] = (1, 2, 3, 4, 5)
_DEFAULT_WINDOW: Final = "09:00-17:00"


@dataclasses.dataclass(frozen=True, slots=True)
class Verdict:
    open: bool
    reason: str
    next_open: datetime | None
    sender_zone: str
    recipient_zone: str | None

    @property
    def retry_after_seconds(self) -> int | None:
        if self.open or self.next_open is None:
            return None
        return max(60, int((self.next_open - datetime.now(UTC)).total_seconds()))

    def as_dict(self) -> dict[str, Any]:
        return {
            "open": self.open,
            "reason": self.reason,
            "next_open": self.next_open.isoformat() if self.next_open else None,
            "sender_zone": self.sender_zone,
            "recipient_zone": self.recipient_zone,
        }


def parse_window(raw: str | None) -> tuple[time, time]:
    """`"09:00-17:00"` → two `time`s. Falls back to the column default.

    A malformed value falls back rather than raising, and logs. The column is
    free text (migration 0001) and the route that writes it validates; a row
    that predates that validation must not stop a send path.
    """
    value = (raw or "").strip() or _DEFAULT_WINDOW
    try:
        start_s, _, end_s = value.partition("-")
        start = time.fromisoformat(start_s.strip())
        end = time.fromisoformat(end_s.strip())
    except ValueError:
        log.warning("unusable send_window; using the default", extra={"value": value})
        return time(9, 0), time(17, 0)
    if start >= end:
        log.warning("send_window does not span forward; using the default")
        return time(9, 0), time(17, 0)
    return start, end


def zone(name: str | None) -> ZoneInfo | None:
    if not name or not str(name).strip():
        return None
    try:
        return ZoneInfo(str(name).strip())
    except (ZoneInfoNotFoundError, ValueError):
        return None


_SETTINGS = text(
    """
    SELECT u.timezone AS sender_zone,
           coalesce(s.send_days, CAST('{1,2,3,4,5}' AS smallint[])) AS send_days,
           coalesce(s.send_window, '09:00-17:00')                   AS send_window
      FROM app_user u
      LEFT JOIN user_setting s ON s.user_id = u.user_id
     WHERE u.user_id = CAST(:u AS uuid)
    """
)

_RECIPIENT_ZONE = text(
    """
    SELECT c.hq_timezone
      FROM person p
      JOIN affiliation a ON a.person_id = p.person_id AND a.valid_to IS NULL
      JOIN company c ON c.company_id = a.company_id
     WHERE p.person_id = CAST(:p AS uuid)
     LIMIT 1
    """
)


def _advance(moment: datetime, tz: ZoneInfo, days: tuple[int, ...], start: time) -> datetime:
    """The next moment that is `start` on an allowed weekday, in `tz`."""
    local = moment.astimezone(tz)
    for step in range(0, 8):
        candidate = (local + timedelta(days=step)).replace(
            hour=start.hour, minute=start.minute, second=0, microsecond=0
        )
        if candidate <= local:
            continue
        if candidate.isoweekday() in days:
            return candidate.astimezone(UTC)
    # Unreachable with a non-empty `days`; a defensive hour rather than a
    # crash, because an empty `send_days` is a row a user could write.
    return moment + timedelta(hours=1)


def is_open(
    session: Session,
    *,
    user_id: str,
    person_id: str | None,
    now: datetime | None = None,
) -> Verdict:
    """Is the window open for this (sender, recipient) pair right now?"""
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    row = session.execute(_SETTINGS, {"u": user_id}).first()
    sender_zone_name = str(row.sender_zone) if row is not None else "UTC"
    days = tuple(int(d) for d in (row.send_days if row is not None else _DEFAULT_DAYS))
    start, end = parse_window(row.send_window if row is not None else None)
    tz = zone(sender_zone_name) or ZoneInfo("UTC")

    recipient_zone_name: str | None = None
    if person_id:
        found = session.execute(_RECIPIENT_ZONE, {"p": person_id}).scalar()
        recipient_zone_name = str(found) if found else None

    local = moment.astimezone(tz)
    if local.isoweekday() not in days:
        return Verdict(
            False, "sender_day", _advance(moment, tz, days or _DEFAULT_DAYS, start),
            sender_zone_name, recipient_zone_name,
        )
    if not (start <= local.time() < end):
        return Verdict(
            False, "sender_window", _advance(moment, tz, days or _DEFAULT_DAYS, start),
            sender_zone_name, recipient_zone_name,
        )

    rtz = zone(recipient_zone_name)
    if rtz is not None:
        there = moment.astimezone(rtz)
        if not (RECIPIENT_EARLIEST <= there.time() < RECIPIENT_LATEST):
            # The next recipient-side opening, which may be before or after the
            # next sender-side one; the caller waits for whichever is later by
            # asking again.
            nxt = there.replace(
                hour=RECIPIENT_EARLIEST.hour,
                minute=RECIPIENT_EARLIEST.minute,
                second=0,
                microsecond=0,
            )
            if nxt <= there:
                nxt = nxt + timedelta(days=1)
            return Verdict(
                False, "recipient_night", nxt.astimezone(UTC),
                sender_zone_name, recipient_zone_name,
            )

    return Verdict(
        True,
        "ok" if rtz is not None else "ok_recipient_zone_unknown",
        None,
        sender_zone_name,
        recipient_zone_name,
    )
