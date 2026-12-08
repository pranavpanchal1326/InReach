"""M9's three stages — `poll`, `reply` and `resurface`.

`handlers.UNIMPLEMENTED` was empty after M8: every kind in §7.1's DAG had a
handler. M9 adds three kinds the DAG does not have, for the reason M5 added
`score` — §11.4 was written after §7.1 and its loop has stages the original
graph never drew.

**Why three and not one.** §7.1's rule is that nothing calls the next stage
directly, and here it earns its keep in three different currencies:

| | Kind | Costs | Fails like |
|---|---|---|---|
| `poll` | one mailbox | N+1 HTTPS round trips and an OAuth exchange | a network outage — retry the whole thing, nothing is lost |
| `reply` | one message | a model call, or a regex sweep | a provider outage — the message is already stored, so the retry is cheap and the body is not re-fetched |
| `resurface` | every due snooze | one indexed `UPDATE` | never, and it must still run when no mailbox is connected |

Folding `reply` into `poll` would mean one lease held across a page of
messages, a classifier outage losing the whole page, and a referral chained
inside the same transaction as the fetch that found it. Folding `resurface`
into `poll` would mean a user whose mailbox grant lapsed never sees a snoozed
thread come back — the one piece of this loop that has nothing to do with a
mailbox.

**The ordering property that matters.** A `reply` item is enqueued by `poll`
and runs at priority 2, which is behind `send` at 1. So a queued letter can go
out *after* an unsubscribe reply arrived and *before* that reply is classified.
That is not a race this module fixes by reordering the queue, and it must not
be: the control is `deliver.guard.assert_sendable`, which reads `suppression`
inside the send's own transaction. §7.10's design is that the guard is the only
thing standing between a draft and a stranger, and a priority number is not a
safety mechanism. `actions.on_unsubscribe` cancels what is queued as well,
which closes the window in the ordinary case and is the second layer rather
than the first.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.account import mailbox as mailbox_mod
from margin.handlers import register
from margin.replies import actions as actions_mod
from margin.replies import classify as classify_mod
from margin.replies import inbox as inbox_mod
from margin.replies import thread as thread_mod
from margin.work import Lease
from margin import work

log = logging.getLogger("margin.handlers.replies")

#: How long to wait when the mailbox cannot be read. §11.4 polls every five
#: minutes, so a deferral of three is shorter than the cadence and costs
#: nothing: the next scheduled poll arrives either way and the dedupe key
#: makes a double enqueue a no-op.
UNAVAILABLE_RETRY_SECONDS = 180


@register("poll")
def poll(
    session: Session,
    lease: Lease,
    client: Any | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Read one mailbox forward from its cursor and enqueue a `reply` per match.

    `subject_id` or `payload.mailbox_id` names the mailbox. `client` and `now`
    are injectable for the reason `handlers.delivery.send` gives: a
    module-level singleton would hold a credential-bearing object for the life
    of the process, which §11.3 forbids.

    Six steps, and step 4 is the one with the privacy property:

    1. the mailbox, and whether its grant is still good
    2. the cursor (`mailbox.history_id`) — absent means *start here*, never
       *read everything*
    3. one `history.list`
    4. per id: fetch, **match, and drop what does not match** (`thread.match`)
    5. store what matched, and enqueue one `reply` item for each new row
    6. advance the cursor — last, so a crash re-reads rather than skipping
    """
    user_id = lease.user_id
    if not user_id:
        raise RuntimeError("a poll item must carry user_id (work.USER_SCOPED)")
    mailbox_id = lease.subject_id or lease.payload.get("mailbox_id")
    if not mailbox_id:
        raise RuntimeError("a poll item needs subject_id or payload.mailbox_id")

    # ── 1. the mailbox ──────────────────────────────────────────────────
    row = (
        session.execute(
            text(
                "SELECT mailbox_id, user_id, provider, address, status, history_id "
                "  FROM mailbox WHERE mailbox_id = CAST(:m AS uuid)"
            ),
            {"m": str(mailbox_id)},
        )
        .mappings()
        .first()
    )
    if row is None:
        return {"polled": 0, "reason": "the mailbox is gone"}
    if row["status"] != "connected":
        # Not an error and not a retry: the user revoked, or Google did. The
        # cadence keeps enqueueing and this keeps saying so, which is what
        # `/health` and §9.3's dashboard read.
        return {"polled": 0, "mailbox_id": str(mailbox_id), "reason": f"status={row['status']}"}

    try:
        token = mailbox_mod.token_for(session, str(mailbox_id))
    except (LookupError, RuntimeError) as exc:
        return {"polled": 0, "mailbox_id": str(mailbox_id), "reason": f"no grant: {exc}"}

    reader = client or inbox_mod.for_config()
    access = reader.access_token(token) if hasattr(reader, "access_token") else token

    # ── 2-3. the cursor, and one history call ───────────────────────────
    since = int(row["history_id"]) if row["history_id"] is not None else None
    try:
        page = reader.history(token=access, since=since)
    except inbox_mod.Expired:
        # The cursor is older than the provider's window. Recovery is a new
        # cursor and an admission, never a search over the mailbox — see
        # `inbox.Expired`. Replies that arrived during the gap are lost, and
        # §8.6's denominator has a hole that this row is the only record of.
        fresh = reader.current_history_id(token=access)
        _advance(session, str(mailbox_id), fresh, now=now)
        session.commit()
        log.warning(
            "reply cursor expired; replies in the gap are lost",
            extra={"mailbox": str(mailbox_id), "from": since, "to": fresh},
        )
        return {
            "polled": 0,
            "mailbox_id": str(mailbox_id),
            "cursor_reset": {"from": since, "to": fresh},
            "reason": "the history cursor was outside the provider's window",
        }
    except inbox_mod.Unavailable as exc:
        # Deferred by raising: `work.fail` applies §7.11's backoff and the row
        # returns to `ready`. Nothing was consumed, so a retry is free.
        raise RuntimeError(f"the mailbox could not be read: {exc}") from exc

    if since is None:
        # A first poll stores the cursor and reads nothing. Back-filling would
        # read mail that arrived before the mailbox was connected.
        _advance(session, str(mailbox_id), page.history_id, now=now)
        session.commit()
        return {
            "polled": 0,
            "mailbox_id": str(mailbox_id),
            "cursor_initialised": page.history_id,
            "reason": "first poll: the cursor is set and nothing is back-filled",
        }

    # ── 4-5. fetch, match, drop, store, enqueue ─────────────────────────
    matched = 0
    stored: list[str] = []
    dropped = 0
    classes_enqueued = 0
    for message_id in page.message_ids:
        try:
            inbound = reader.get(token=access, message_id=message_id)
        except inbox_mod.Unavailable as exc:
            # One unreadable message must not cost the page. The cursor is not
            # advanced past it in this tick — it is advanced to the page's own
            # new cursor below, so this message is simply missed, and the log
            # row is the record of it.
            log.warning("message unreadable", extra={"id": message_id, "error": str(exc)})
            continue
        if inbound is None:
            continue

        found = thread_mod.match(session, inbound)
        if found is None:
            # **The privacy boundary.** Nothing is written, nothing is logged
            # about the message's content, and the body goes out of scope with
            # the loop. See `replies.thread`'s docstring.
            dropped += 1
            continue
        matched += 1
        message_row = thread_mod.store(session, inbound, found)
        if message_row is None:
            continue  # already stored: a re-delivered history page
        stored.append(message_row)
        enqueued = work.enqueue(
            session,
            "reply",
            subject_id=message_row,
            user_id=found.user_id,
            payload=json.dumps(
                {
                    "message_id": message_row,
                    "outbox_id": found.outbox_id,
                    "matched_on": found.matched_on,
                    "trace_id": lease.payload.get("trace_id"),
                }
            ),
            dedupe_key=f"reply:{message_row}",
        )
        if enqueued:
            classes_enqueued += 1

    # ── 6. the cursor, last ─────────────────────────────────────────────
    _advance(session, str(mailbox_id), page.history_id, now=now)
    session.commit()
    return {
        "polled": len(page.message_ids),
        "mailbox_id": str(mailbox_id),
        "matched": matched,
        "stored": len(stored),
        "dropped_unmatched": dropped,
        "enqueued": classes_enqueued,
        "cursor": page.history_id,
        "page_full": len(page.message_ids) >= inbox_mod.MAX_PER_POLL,
    }


def _advance(session: Session, mailbox_id: str, history_id: int | None, *, now: datetime | None) -> None:
    """Store the cursor and the poll time. Monotonic: the cursor never moves
    backwards, because two overlapping ticks would otherwise let the older
    page's cursor overwrite the newer one's and re-read a page forever."""
    session.execute(
        text(
            """
            UPDATE mailbox
               SET history_id = CASE
                       WHEN :h IS NULL THEN history_id
                       WHEN history_id IS NULL THEN :h
                       ELSE greatest(history_id, :h) END,
                   last_polled_at = :at
             WHERE mailbox_id = CAST(:m AS uuid)
            """
        ),
        {"m": mailbox_id, "h": history_id, "at": now or datetime.now(UTC)},
    )


@register("reply")
def reply(session: Session, lease: Lease) -> dict[str, Any]:
    """Classify one stored message and apply §11.4's action for its class.

    `subject_id` or `payload.message_id` names the message. The body is read
    from the database rather than re-fetched: the provider has already been
    asked once, and a classifier retry that went back to Gmail would make a
    model outage cost an API call and a token exchange.

    **The classification is stored before the action runs**, in the same
    transaction. If the action fails, the retry re-classifies — which is
    cheap and deterministic for `lexical`, and correct for a model, because a
    `reply` item that failed halfway must not leave a message labelled and
    unacted-upon in a way that looks finished.
    """
    message_id = lease.subject_id or lease.payload.get("message_id")
    if not message_id:
        raise RuntimeError("a reply item needs subject_id or payload.message_id")

    stored = thread_mod.read(session, str(message_id))
    if stored is None:
        return {"classified": 0, "reason": "the message is gone"}
    if stored["direction"] != "inbound":
        # Defensive, and it has a real cause: `mark_sent` writes outbound rows
        # into the same table, and an operator enqueueing a `reply` by hand
        # from the thread view could name one.
        return {"classified": 0, "reason": "an outbound message has nothing to classify"}

    inbound = _as_inbound(stored)
    label = classify_mod.classify(inbound)

    session.execute(
        text(
            """
            UPDATE message
               SET classification = :klass, classifier = :by,
                   confidence = :conf, classified_at = now()
             WHERE message_id = CAST(:m AS uuid)
            """
        ),
        {
            "m": str(message_id),
            "klass": label.klass,
            "by": label.classifier[:120],
            "conf": round(label.confidence, 4),
        },
    )

    ctx: dict[str, Any] = {
        **stored,
        "outbox_id": lease.payload.get("outbox_id"),
        "trace_id": lease.payload.get("trace_id"),
        "recipient": _recipient_of(session, str(stored["thread_id"])),
        "user_name": _user_name(session, str(stored["user_id"])),
        "raw": b"",
    }
    applied = actions_mod.apply(session, ctx=ctx, label=label)
    session.commit()

    return {
        "classified": 1,
        "message_id": str(message_id),
        "thread_id": str(stored["thread_id"]),
        "label": label.as_dict(),
        "applied": applied.as_dict(),
    }


def _as_inbound(stored: dict[str, Any]) -> inbox_mod.Inbound:
    """A stored row back into an `Inbound`, so one classifier serves both paths.

    The headers are **not** stored (migration 0010 keeps the allow-list in
    memory only, and `KEEP_HEADERS` says why), so a re-classification from the
    database cannot use `from_headers`. That is a real and stated limitation:
    the header verdict is reached on the poll, written to `classification`, and
    a later re-run of this stage falls through to the prose classifier.
    `on_bounce` is the one action that needs the raw message and it is given an
    empty one here, which is why it returns "no outbox row matched" rather than
    mis-deriving a class — see its docstring.
    """
    received = stored.get("received_at")
    return inbox_mod.Inbound(
        provider_msg_id=str(stored["message_id"]),
        provider_thread_id=None,
        rfc_message_id=None,
        in_reply_to=None,
        references=None,
        from_address=stored.get("from_address"),
        to_address=None,
        subject=None,
        body_text=str(stored.get("body_text") or ""),
        received_at=received if isinstance(received, datetime) else datetime.now(UTC),
        headers={},
    )


def _recipient_of(session: Session, thread_id: str) -> str | None:
    """The address this thread's letters went to — `on_unsubscribe`'s fallback."""
    return session.execute(
        text(
            "SELECT recipient FROM outbox WHERE thread_id = CAST(:t AS uuid) "
            " ORDER BY sent_at DESC NULLS LAST LIMIT 1"
        ),
        {"t": thread_id},
    ).scalar()


def _user_name(session: Session, user_id: str) -> str | None:
    """The sender's own name — `referral.extract`'s second exclusion, so that
    "talk to Priya" in a reply to Priya does not refer Priya to herself."""
    return session.execute(
        text("SELECT display_name FROM app_user WHERE user_id = CAST(:u AS uuid)"),
        {"u": user_id},
    ).scalar()


@register("resurface")
def resurface(session: Session, lease: Lease, now: datetime | None = None) -> dict[str, Any]:
    """Return every due snoozed thread to `open` — §11.4's "and resurface".

    Corpus-scoped rather than per-user (it is not in `work.USER_SCOPED`) and
    that is the right half: the sweep is one indexed `UPDATE` over every due
    row, and splitting it per user would turn one query into one query per
    account for a table whose index already answers the question in one pass.

    Idempotent, and it must still run when no mailbox is connected — which is
    the whole reason it is not part of `poll`.
    """
    result = actions_mod.resurface(session, now=now)
    session.commit()
    return result
