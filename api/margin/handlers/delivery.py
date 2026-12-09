"""M8's stage — `send`. The last kind that was in `handlers.UNIMPLEMENTED`.

One claim, one message, and seven questions asked in an order that is itself
the design. Each one can only be asked once the one before it has been
answered, and each has a different failure shape:

| | Question | If the answer is no |
|---|---|---|
| 1 | is there a claimable row? | the item completes; another worker has it, or it is already sent |
| 2 | is the window open? (§11.6) | **defer** to `next_open` |
| 3 | is there room? (§7.10's ladder and bucket) | **defer**, or report that no mailbox is connected |
| 4 | may this ever be sent? (§0.4, §11.5) | `state = 'suppressed'`, and the item **completes** |
| 5 | will it authenticate? (§7.10) | `state = 'failed'`, naming the missing record |
| 6 | did the provider take it? | `sent`, `uncertain`, `bounced` or a retry |
| 7 | charge the quota | — |

**Four of the seven answers are a deferral rather than a failure, and that is
the point.** A send is the one stage in this system where the cost of being
wrong is unrecoverable: a letter cannot be unsent, and a letter sent twice is
worse than one never sent (§7.10). So every condition that time fixes defers,
`work.fail`'s attempt budget is spent only on conditions that time does not
fix, and the single ambiguous case has a state of its own that no automatic
path leaves.

**Question 4 completes the work item rather than failing it.** A guard refusal
is an *outcome*: the row goes to `suppressed`, the audit row is written, and
retrying would produce the same refusal five times and then a `failed` work
item that reads like a bug. §10.2's exit test wants those audit rows, not a
dead queue.

**The quota is charged after the provider answered.** `margin.quota`'s
docstring sets the rule — "metered calls are charged on return" — and the
over-send that would otherwise allow is bounded by question 3, which reads
the ladder before anything is offered to anybody.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import quota
from margin.account import mailbox as mailbox_mod
from margin.config import settings
from margin.deliver import auth as auth_mod
from margin.deliver import bounce as bounce_mod
from margin.deliver import guard, window
from margin.deliver import outbox as outbox_mod
from margin.deliver import render as render_mod
from margin.deliver import transport as transport_mod
from margin.handlers import register
from margin.work import Lease

log = logging.getLogger("margin.handlers.delivery")

#: How long to wait when no mailbox is connected. Long, because the fix is a
#: person doing something, and short of forever, because they may well do it.
NO_MAILBOX_RETRY_SECONDS = 6 * 3600

#: How long to wait when DNS could not be asked. §7.10's authentication check
#: must not turn a resolver outage into a refusal (`deliver.auth`).
DNS_RETRY_SECONDS = 15 * 60


def _rendered(lease: outbox_mod.Lease) -> render_mod.Rendered:
    """Rebuild the `Rendered` from `outbox.payload` — never re-compose it.

    This is the reason the payload column exists (migration 0009). The bytes
    that were hashed into `idempotency_key` are the bytes stored here, and a
    handler that re-rendered would be able to send a body the key does not
    describe.
    """
    payload = lease.payload or {}
    body = str(payload.get("body_text") or "")
    return render_mod.Rendered(
        recipient=lease.recipient,
        sender=str(payload.get("sender") or ""),
        subject=str(payload.get("subject") or ""),
        body_text=body,
        headers=dict(payload.get("headers") or {}),
        rfc_message_id=str(payload.get("rfc_message_id") or ""),
        unsubscribe_token=lease.unsubscribe_token,
        body_hash=str(payload.get("body_hash") or render_mod.body_hash(body)),
        idempotency_key=render_mod.idempotency_key(
            draft_id=lease.draft_id,
            recipient=lease.recipient,
            digest=str(payload.get("body_hash") or render_mod.body_hash(body)),
        ),
    )


@register("send")
def send(
    session: Session,
    lease: Lease,
    transport: Any | None = None,
    resolver: Any | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Send one outbox row. `subject_id` or `payload.outbox_id` names it.

    `transport` and `resolver` are parameters so a test can inject them;
    production passes neither and `transport.for_config()` and
    `dnsq.SystemResolver` decide. A module-level singleton would hold a
    credential-bearing object for the life of the process, which §11.3 forbids
    for the refresh token and this keeps true for the client that uses it.

    `now` is the third injectable and for the same reason — §11.6's window and
    §7.10's per-domain bucket both read a clock, and a test whose outcome
    depends on the hour it runs at is a test that reports the time of day. The
    dispatcher passes none of the three; `/tick` calls this with
    `(session, lease)`.
    """
    user_id = lease.user_id
    if not user_id:
        raise RuntimeError("a send item must carry user_id (work.USER_SCOPED)")
    outbox_id = lease.subject_id or lease.payload.get("outbox_id")
    if not outbox_id:
        raise RuntimeError("a send item needs subject_id or payload.outbox_id")

    # ── 1. claim ────────────────────────────────────────────────────────
    outbox_mod.recover_expired_leases(session)
    claimed = outbox_mod.claim(session, limit=1, only=str(outbox_id))
    if not claimed:
        state = session.execute(
            text("SELECT state FROM outbox WHERE outbox_id = CAST(:o AS uuid)"),
            {"o": str(outbox_id)},
        ).scalar()
        session.commit()
        # Not an error in any of the three cases: already sent (the ordinary
        # one, after a redelivered work item), leased by another worker, or
        # `uncertain` and waiting for a person.
        return {"sent": 0, "outbox_id": str(outbox_id), "reason": f"not claimable: {state}"}
    row = claimed[0]
    session.commit()

    # ── 2. the window (§11.6) ───────────────────────────────────────────
    person_id = session.execute(
        text("SELECT person_id FROM draft WHERE draft_id = CAST(:d AS uuid)"),
        {"d": row.draft_id},
    ).scalar()
    verdict = window.is_open(
        session,
        user_id=user_id,
        person_id=str(person_id) if person_id else None,
        now=now,
    )
    if not verdict.open:
        wait = verdict.retry_after_seconds or 3600
        outbox_mod.defer(session, row.outbox_id, seconds=wait, reason=f"window:{verdict.reason}")
        session.commit()
        return {
            "sent": 0,
            "outbox_id": row.outbox_id,
            "deferred": wait,
            "reason": f"window:{verdict.reason}",
            "window": verdict.as_dict(),
        }

    # ── 3. room (§7.10's ladder and per-domain bucket) ──────────────────
    room = guard.room_to_send(session, user_id=user_id, address=row.recipient, now=now)
    if not room.ok:
        wait = room.retry_after_seconds or NO_MAILBOX_RETRY_SECONDS
        outbox_mod.defer(session, row.outbox_id, seconds=wait, reason=f"room:{room.reason}")
        session.commit()
        return {
            "sent": 0,
            "outbox_id": row.outbox_id,
            "deferred": wait,
            "reason": f"room:{room.reason}",
            "room": room.as_dict(),
        }

    # ── 4. the guard (§0.4, §7.10, §11.5) ───────────────────────────────
    actor = str(
        session.execute(
            text("SELECT address FROM mailbox WHERE mailbox_id = CAST(:m AS uuid)"),
            {"m": row.mailbox_id},
        ).scalar()
        or "system"
    )
    try:
        guard.assert_sendable(
            session, row.recipient,
            # §11.7's lifetime cap needs the person, not the address — one
            # person can be reachable at several addresses, and a cap keyed on
            # the address would be two letters per *guess* rather than two per
            # human. `person_id` is already resolved above for the sending
            # window, so this is the cap's one call site, on the only path a
            # real letter takes.
            person_id=str(person_id) if person_id else None,
            user_id=user_id, actor=actor,
            trace_id=lease.payload.get("trace_id"),
        )
    except guard.Blocked as blocked:
        outbox_mod.mark_suppressed(
            session, row.outbox_id, detail=f"{blocked.reason}: {blocked.detail}"
        )
        session.commit()
        return {
            "sent": 0,
            "outbox_id": row.outbox_id,
            "blocked": blocked.reason,
            "detail": blocked.detail,
        }

    # ── 5. authentication (§7.10) ───────────────────────────────────────
    message = _rendered(row)
    sender_domain = message.sender.strip().lower().rsplit("@", 1)[-1].rstrip(">")
    if settings().send_require_auth:
        authentication = auth_mod.check(sender_domain, resolver=resolver)
        if authentication.undetermined:
            outbox_mod.defer(
                session, row.outbox_id, seconds=DNS_RETRY_SECONDS, reason="auth:dns_undetermined"
            )
            session.commit()
            return {
                "sent": 0,
                "outbox_id": row.outbox_id,
                "deferred": DNS_RETRY_SECONDS,
                "reason": "auth:dns_undetermined",
                "authentication": authentication.as_dict(),
            }
        if not authentication.ok:
            outbox_mod.mark_failed(
                session,
                row.outbox_id,
                detail=(
                    f"the sending domain {sender_domain} fails §7.10's prerequisite: "
                    f"{authentication.summary}. Publish SPF and DMARC before sending "
                    "from it."
                ),
            )
            session.commit()
            return {
                "sent": 0,
                "outbox_id": row.outbox_id,
                "reason": f"auth:{authentication.summary}",
                "authentication": authentication.as_dict(),
            }

    # ── 6. the provider ─────────────────────────────────────────────────
    client = transport or transport_mod.for_config()
    try:
        token = mailbox_mod.token_for(session, row.mailbox_id)
    except (LookupError, RuntimeError) as exc:
        # The grant went away between approval and now — a revoke, most
        # likely. Nothing to retry; the user reconnects and re-approves.
        outbox_mod.mark_failed(session, row.outbox_id, detail=f"no grant: {exc}")
        session.commit()
        return {"sent": 0, "outbox_id": row.outbox_id, "reason": "no_grant", "detail": str(exc)}

    try:
        result = client.send(token=token, message=message)
    except transport_mod.Ambiguous as exc:
        outbox_mod.mark_uncertain(session, row.outbox_id, detail=str(exc))
        session.commit()
        return {"sent": 0, "outbox_id": row.outbox_id, "state": "uncertain", "detail": str(exc)}
    except transport_mod.Refused as exc:
        bounce_class = bounce_mod.classify(status=exc.status, diagnostic=exc.detail)
        applied = bounce_mod.apply(
            session,
            outbox_id=row.outbox_id,
            bounce_class=bounce_class,
            status=exc.status,
            diagnostic=exc.detail,
        )
        session.commit()
        return {
            "sent": 0,
            "outbox_id": row.outbox_id,
            "state": applied.outbox_state,
            "bounce": applied.as_dict(),
        }
    except transport_mod.Transient as exc:
        # The provider answered and did not take it. Back to `queued` with the
        # queue's own backoff, and `work.fail` is what the caller raises into —
        # so this is re-raised rather than swallowed.
        outbox_mod.defer(session, row.outbox_id, seconds=120, reason=f"transient:{exc}")
        session.commit()
        raise

    sent = outbox_mod.mark_sent(
        session,
        row,
        provider_msg_id=result.provider_msg_id,
        provider_thread_id=result.provider_thread_id,
        rfc_message_id=result.rfc_message_id,
        actor=actor,
        trace_id=lease.payload.get("trace_id"),
    )

    # ── 7. the meter ────────────────────────────────────────────────────
    charged = quota.consume(session, mailbox_mod.SEND_RESOURCE, 1, user_id=user_id)
    session.commit()
    if not charged:
        # Question 3 said there was room and the ledger says there is not,
        # which means another worker spent the last of it between the two.
        # The message has gone; the honest thing is to say the ladder was
        # exceeded by one rather than to pretend it was not.
        log.warning(
            "send charged against an exhausted window",
            extra={"outbox_id": row.outbox_id, "user": user_id},
        )
    return {
        "sent": 1,
        **sent,
        "recipient_domain": row.recipient_domain,
        "quota_charged": charged,
        "sends_left": mailbox_mod.sends_remaining(session, user_id),
    }
