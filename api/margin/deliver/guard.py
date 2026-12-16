"""§7.10's development guard, and the three limits that sit beside it.

Four independent controls stand between a draft and a stranger's inbox, and
they are independent on purpose: §0.4's rule is "no emails to real founders",
and a rule enforced in one place is a rule one edit removes.

| Control | Where | What it refuses |
|---|---|---|
| `SEND_ENABLED` | `margin.config` | every send, when false |
| the allowlist | `assert_sendable` | any address nobody put on it, outside production |
| suppression | `assert_sendable` | an address or a domain that asked to stop (§11.5) |
| the quotas | `room_to_send` | more than the warmup ladder or the per-domain bucket allows |

The first two are the ones that keep this repository honest and they are
checked in that order, so a fresh checkout with no configuration refuses
everything twice.

**Default-deny, and the empty allowlist is the proof.** §7.10: "An empty
allowlist sends to nobody, which is the correct behaviour for a fresh
checkout." `tests/test_m8_guard.py` asserts it throws, which is the test
§10.2's M8 line asks for by name.

**A refusal is a row.** Every blocked real address writes `audit_log` with
action `send_blocked` — the exit test's "`send.blocked` entries in `audit_log`
for every real address attempted" (migration 0009 says why the verb is spelled
with an underscore). A guard that refuses silently cannot be shown to have
refused, and "show the audit log proving real founders were blocked" is the
demo §10.2 asks for.

**Suppression is checked here and nowhere else is allowed to skip it.**
§7.10: "One table, checked inside `assert_sendable()`, never bypassed."
`margin.account.consent` writes it, `margin.retrieval.search` keeps an
opted-out company out of the list in the first place, and this is the last
gate before the transport.
"""

from __future__ import annotations

import dataclasses
import logging
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import quota
from margin.account import consent
from margin.config import settings

log = logging.getLogger("margin.deliver.guard")

#: `email_candidate.status` values a letter may be sent to.
#:
#: Two of M2's six, and the two that were left out are the point.
#: `guessed` — which `docs/04` calls `probable` in prose — is a pattern plus a
#: live MX with nothing having adjudicated it, and §7.10 prices a wrong guess
#: in sender reputation that degrades every letter after it. `unverifiable` is
#: a provider that answers uniformly, so it carries no mailbox-level
#: information at all.
#:
#: **This constant exists because the prose name was in a query.**
#: `generate.routes._TOP_CANDIDATES` filtered `status IN ('confirmed',
#: 'probable')`, and `probable` is not in the column's CHECK vocabulary —
#: `docs/04` §6's five prose names map onto the schema's six, and `probable`
#: maps to `guessed` (`emails.waterfall`'s table). The filter therefore matched
#: `confirmed` only, which is the safe direction and was still a query that did
#: not do what it said. One constant, named in the schema's own vocabulary, is
#: what stops that recurring.
SENDABLE_STATUSES: Final[tuple[str, ...]] = ("confirmed", "inferred")

#: The statuses a letter may be *drafted* to: the sendable two, plus `guessed`.
#: ADR-0006 is the argument in full. Briefly: on a real sample M2's waterfall
#: ends at `guessed` for nearly every founder (147 of 148 in its measured
#: cohort, with port 25 closed and most domains on opaque providers), so a
#: drafting rule tied to `SENDABLE_STATUSES` meant the product wrote no
#: letters at all on real data — the list collapsed into `thin` and the queue
#: stayed empty. Drafting costs nothing that reaches a stranger; sending does.
#: So the line moves for drafting and **not** for sending: `outbox._ADDRESS`
#: and this module's checks still read `SENDABLE_STATUSES`, the review screen
#: says the address is a guess, and approval of a guessed-only letter is
#: refused with that reason. `unverifiable` stays out of both: it carries no
#: mailbox-level information, so a letter drafted to it has nowhere to go.
DRAFTABLE_STATUSES: Final[tuple[str, ...]] = (*SENDABLE_STATUSES, "guessed")

#: §7.10's per-domain token bucket: "1 message per domain per 6 h, 3/day
#: maximum. Twenty letters to the same company in an afternoon is the clearest
#: possible spam signal."
DOMAIN_WINDOW_HOURS: Final = 6
DOMAIN_PER_WINDOW: Final = 1
DOMAIN_PER_DAY: Final = 3


class Blocked(RuntimeError):
    """A send that must not happen. Carries the control that refused it.

    `reason` is a short machine-readable token (`allowlist`, `suppressed`,
    `send_disabled`), because it ends up in `audit_log.subject` and in a
    `work_item.last_error`, and both are read by people grepping for one kind
    of refusal.
    """

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


def allowlist() -> frozenset[str]:
    """§7.10's `MARGIN_SEND_ALLOWLIST`, parsed. Empty means nobody.

    `frozenset(os.environ.get(...).split(","))` — §7.10's own line — yields
    `{""}` for an unset variable, which is a set containing the empty string
    rather than an empty set. Harmless there because no address is empty, and
    corrected here anyway: a control whose written form differs from its
    behaviour invites somebody to reason about the written form.
    """
    raw = settings().send_allowlist
    return frozenset(a.strip().lower() for a in raw.split(",") if a.strip())


def is_production() -> bool:
    return settings().margin_env.strip().lower() == "production"


def suppressed_as(session: Session, address: str) -> str | None:
    """`'address'`, `'domain'`, or `None`. §11.5's two shapes.

    One statement, so a suppression written between two checks cannot be
    missed by both.
    """
    clean = (address or "").strip().lower()
    domain = clean.rsplit("@", 1)[1] if "@" in clean else ""
    row = session.execute(
        text(
            """
            SELECT bool_or(address_sha256 = :h)       AS by_address,
                   bool_or(domain = :d)               AS by_domain
              FROM suppression
             WHERE address_sha256 = :h OR domain = :d
            """
        ),
        {"h": consent.address_hash(clean), "d": domain},
    ).first()
    if row is None:
        return None
    if row.by_address:
        return "address"
    if row.by_domain:
        return "domain"
    return None


def record_block(
    session: Session,
    *,
    address: str,
    reason: str,
    user_id: str | None = None,
    actor: str = "system",
    trace_id: str | None = None,
) -> None:
    """Write the `send_blocked` row. Never the address in clear.

    The subject is `<reason>:<sha256-prefix>` and the full hash is not needed:
    the question this row answers is *did the guard refuse a real address*, and
    an audit table holding the plaintext addresses of people who were never
    contacted would be a second copy of the corpus with none of the
    justification `email_candidate` has.
    """
    digest = consent.address_hash(address)
    session.execute(
        text(
            "INSERT INTO audit_log (user_id, actor, action, subject, trace_id) "
            "VALUES (CAST(:u AS uuid), :actor, 'send_blocked', :subject, :trace)"
        ),
        {
            "u": user_id,
            "actor": actor,
            "subject": f"{reason}:{digest[:16]}",
            "trace": trace_id,
        },
    )


#: §11.7's lifetime cap: **two messages per recipient person, ever, across the
#: platform, unless they reply.**
#:
#: The TODO this closes sat in `retrieval/search.py` with a precise reason —
#: "`outbox` has no rows until the send path exists, and a predicate over an
#: empty table is untestable rather than merely unused". M8 shipped and the
#: precondition went with it, which left the product's central anti-spam
#: promise as a comment (`docs/23-release-readiness-gaps.md` P1.2).
LIFETIME_CAP: Final = 2

#: Outbox states that count as *having contacted this person*.
#:
#: `queued` and `leased` count, and that is the conservative choice on purpose:
#: a message waiting in the outbox is one this system has committed to sending,
#: so excluding them would let two drafts race past a cap of two. `bounced`
#: counts because the recipient's server saw it. **`suppressed` and `failed` do
#: not**, because nothing ever left — counting a refusal as a contact would let
#: the guard exhaust somebody's lifetime budget by refusing to write to them.
CONTACT_STATES: Final[tuple[str, ...]] = ("queued", "leased", "sent", "bounced", "uncertain")


@dataclasses.dataclass(frozen=True, slots=True)
class Lifetime:
    """How many times this person has been contacted, and whether they answered."""

    person_id: str
    contacts: int
    replied: bool

    @property
    def capped(self) -> bool:
        """A reply lifts the cap for good: §11.7's "unless they reply".

        The asymmetry is deliberate. Two unanswered letters is the limit of
        what this product considers defensible; once somebody has written back,
        the correspondence is theirs as much as ours, and a cap on it would be
        an odd thing to enforce on their behalf.
        """
        return not self.replied and self.contacts >= LIFETIME_CAP

    def as_dict(self) -> dict[str, Any]:
        return {**dataclasses.asdict(self), "cap": LIFETIME_CAP, "capped": self.capped}


@dataclasses.dataclass(frozen=True, slots=True)
class Inbox:
    """How many letters one **address** has received, and whether it answered.

    No address in it, so `as_dict` is safe to log (§11.11): the caller has the
    address already and nothing downstream needs it back.
    """

    contacts: int
    replied: bool

    @property
    def capped(self) -> bool:
        return not self.replied and self.contacts >= LIFETIME_CAP

    def as_dict(self) -> dict[str, Any]:
        return {**dataclasses.asdict(self), "cap": LIFETIME_CAP, "capped": self.capped}


def inbox_contacts(session: Session, address: str) -> Inbox:
    """§11.7's count for one **inbox**, across every user and every person row.

    P3.5. The per-person count assumes one human is one `person` row, and the
    corpus breaks that both ways. Guessed addresses collide — the dev corpus
    has fourteen, `choraria@…` and `agarwal@…` among them, each guessed for two
    co-founders who share a surname — and those are different people who must
    not be merged, yet a letter to either lands in one mailbox. The cap is a
    promise to whoever reads that mailbox, so it is counted here as well.

    A reply is an inbound message **from this address**, matched the way the
    count is, case and surrounding space aside. Same states as the person
    count, for the same reasons (`CONTACT_STATES`).
    """
    row = session.execute(
        text(
            """
            SELECT
              (SELECT count(*)
                 FROM outbox o
                WHERE lower(btrim(o.recipient)) = :a
                  AND o.state = ANY(:states))                      AS contacts,
              EXISTS (SELECT 1
                        FROM message m
                       WHERE m.direction = 'inbound'
                         AND lower(btrim(m.from_address)) = :a)    AS replied
            """
        ),
        {"a": (address or "").strip().lower(), "states": list(CONTACT_STATES)},
    ).one()
    return Inbox(contacts=int(row.contacts), replied=bool(row.replied))


def lifetime_contacts(session: Session, person_id: str) -> Lifetime:
    """§11.7's count for one person, **across every user of the platform**.

    One statement, and the `user_id` scoping that governs the rest of this
    schema is deliberately absent. The cap is a promise to the *recipient*, and
    a per-user cap would mean the tenth user of this tool is the tenth stranger
    to write to the same founder twice — which is precisely the outcome §11.1
    gives as the reason suppression is global.

    A reply is read from `message.direction = 'inbound'` rather than from
    `thread.state`, because `state` moves on for reasons that are not replies
    (`snoozed`, `closed`, `bounced`) and an auto-responder is classified but
    still inbound. §11.4's `auto_reply` class is the one case where that is
    arguably too generous, and it is left generous on purpose: an out-of-office
    means a human mailbox received it, and treating that as permission to write
    twice more would be the wrong way to resolve the doubt.
    """
    row = session.execute(
        text(
            """
            SELECT
              (SELECT count(*)
                 FROM outbox o
                 JOIN draft d ON d.draft_id = o.draft_id
                WHERE d.person_id = CAST(:p AS uuid)
                  AND o.state = ANY(:states))                      AS contacts,
              EXISTS (SELECT 1
                        FROM message m
                        JOIN thread t ON t.thread_id = m.thread_id
                       WHERE t.person_id = CAST(:p AS uuid)
                         AND m.direction = 'inbound')              AS replied
            """
        ),
        {"p": str(person_id), "states": list(CONTACT_STATES)},
    ).one()
    return Lifetime(
        person_id=str(person_id), contacts=int(row.contacts), replied=bool(row.replied)
    )


def assert_sendable(
    session: Session,
    address: str,
    *,
    person_id: str | None = None,
    user_id: str | None = None,
    actor: str = "system",
    trace_id: str | None = None,
) -> None:
    """§7.10, verbatim in behaviour and with the suppression table real.

    Raises `Blocked` and writes the audit row before raising, so a caller that
    swallows the exception still leaves the evidence. The write is on this
    session and is committed by the caller's transaction: a blocked send does
    not roll back, because the refusal is the outcome rather than an error.
    """
    clean = (address or "").strip().lower()
    if not clean or "@" not in clean:
        raise Blocked("malformed", f"{address!r} is not an address")

    if not settings().send_enabled:
        record_block(
            session, address=clean, reason="send_disabled", user_id=user_id,
            actor=actor, trace_id=trace_id,
        )
        raise Blocked(
            "send_disabled",
            "Sending is switched off on this deployment (SEND_ENABLED is false). Nothing is sent until a person switches it on.",
        )

    if not is_production() and clean not in allowlist():
        record_block(
            session, address=clean, reason="allowlist", user_id=user_id,
            actor=actor, trace_id=trace_id,
        )
        raise Blocked(
            "allowlist",
            f"non-production send to {clean} refused: it is not in "
            "MARGIN_SEND_ALLOWLIST, which is default-deny.",
        )

    shape = suppressed_as(session, clean)
    if shape is not None:
        record_block(
            session, address=clean, reason=f"suppressed_{shape}", user_id=user_id,
            actor=actor, trace_id=trace_id,
        )
        raise Blocked(
            "suppressed",
            f"this {shape} is on the suppression list and never leaves it "
            "automatically.",
        )

    # §11.7's lifetime cap, checked last of the four because it is the only one
    # that needs a person rather than an address. `person_id=None` skips it,
    # which is how `tools/*.py` and the address-level tests keep working — and
    # why `handlers.delivery` passes the draft's person: a cap enforced only
    # where somebody remembered to pass an argument is not a cap. The send
    # handler is the one path a real letter takes, and it passes it.
    if person_id is not None:
        life = lifetime_contacts(session, person_id)
        if life.capped:
            record_block(
                session, address=clean, reason="lifetime_cap", user_id=user_id,
                actor=actor, trace_id=trace_id,
            )
            raise Blocked(
                "lifetime_cap",
                f"This person has been contacted {life.contacts} times across the "
                f"platform and has not replied. The lifetime cap is {LIFETIME_CAP}.",
            )
        # P3.5: the same cap per inbox, for a mailbox reached through more than
        # one person row. Skipped once *this* person has replied — "unless they
        # reply" is theirs to lift, and an inbox count must not take it back.
        if not life.replied:
            inbox = inbox_contacts(session, clean)
            if inbox.capped:
                record_block(
                    session, address=clean, reason="lifetime_cap", user_id=user_id,
                    actor=actor, trace_id=trace_id,
                )
                raise Blocked(
                    "lifetime_cap",
                    f"This address has received {inbox.contacts} letters across the "
                    "platform, addressed to more than one person on file, and has not "
                    f"replied. The lifetime cap is {LIFETIME_CAP} per inbox as well as "
                    "per person.",
                )


# ════════════════════════════════════════════════════════════════════════
# the two rate limits — §7.10's warmup ladder and its per-domain bucket
# ════════════════════════════════════════════════════════════════════════


@dataclasses.dataclass(frozen=True, slots=True)
class Room:
    """Whether there is room to send this message now, and why not.

    `retry_after_seconds` is `None` for a refusal that waiting does not fix
    (no mailbox connected) and a number for one that does (the bucket). The
    send handler uses the distinction to choose between failing the item and
    deferring it, and conflating them would either spin on a hopeless row or
    give up on a row that would succeed in four hours.
    """

    ok: bool
    reason: str
    retry_after_seconds: int | None
    user_sends_left: int
    domain_in_window: int
    domain_today: int

    def as_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


_DOMAIN_COUNTS = text(
    """
    SELECT count(*) FILTER (WHERE sent_at > :window) AS in_window,
           count(*) FILTER (WHERE sent_at > :day)    AS today,
           max(sent_at)                              AS last_sent
      FROM outbox
     WHERE recipient_domain = :domain AND sent_at IS NOT NULL
    """
)


def room_to_send(
    session: Session, *, user_id: str, address: str, now: datetime | None = None
) -> Room:
    """§7.10's two volume limits, asked together.

    Deliberately *not* part of `assert_sendable`. The guard answers "may this
    message ever be sent"; this answers "may it be sent now", and the send
    handler must be able to defer on the second without recording the first.
    Folding them together is how a rate limit ends up suppressing an address.
    """
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    domain = (address or "").strip().lower().rsplit("@", 1)[-1]

    from margin.account import mailbox as mailbox_mod

    left = mailbox_mod.sends_remaining(session, user_id)
    counts = session.execute(
        _DOMAIN_COUNTS,
        {
            "domain": domain,
            "window": moment - timedelta(hours=DOMAIN_WINDOW_HOURS),
            "day": moment - timedelta(hours=24),
        },
    ).one()
    in_window = int(counts.in_window or 0)
    today = int(counts.today or 0)

    if left <= 0:
        # Either no mailbox (which waiting does not fix and the caller must
        # distinguish) or today's ladder is spent (which the next UTC window
        # fixes). `sends_remaining` returns 0 for both, so the mailbox count
        # decides which.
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
            return Room(False, "no_mailbox", None, 0, in_window, today)
        reset = quota.next_reset(mailbox_mod.SEND_RESOURCE, moment)
        return Room(
            False,
            "warmup_cap",
            max(60, int((reset - moment).total_seconds())),
            0,
            in_window,
            today,
        )

    if today >= DOMAIN_PER_DAY:
        return Room(False, "domain_daily", 24 * 3600, left, in_window, today)
    if in_window >= DOMAIN_PER_WINDOW:
        last = counts.last_sent
        wait = DOMAIN_WINDOW_HOURS * 3600
        if last is not None:
            elapsed = (moment - last.astimezone(UTC)).total_seconds()
            wait = max(60, int(DOMAIN_WINDOW_HOURS * 3600 - elapsed))
        return Room(False, "domain_window", wait, left, in_window, today)

    return Room(True, "ok", None, left, in_window, today)
