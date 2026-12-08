"""The numbers §8.6 and §11.9 ask for — and the one exclusion that makes them
worth reading.

> **North star** | **Replies per user per week** | The only number that is
> simultaneously the user's goal and the proof the ranking is right.

> Counting an out-of-office as a reply corrupts every downstream metric and
> every fitted prior in §7.13.

So every function here reads `classify.NOT_ENGAGEMENT` rather than spelling the
excluded classes out. One constant, one definition, four readers (this module,
`actions`, the thread view and `§7.13`'s eventual fitting) — because the way
this number goes wrong is not a bug in a query, it is the fourth query somebody
writes without remembering the exclusion.

**What is *not* reported here.**

§8.6 is explicit, and M9 does not change it:

> Reply rate, once ≥ 200 letters have been sent. Honestly reported … No
> reply-rate claim is made. None has been earned.

`reply_rate` therefore returns the ratio **and** the denominator **and**
`earned: false` until the denominator clears §8.6's threshold. A function that
returned `0.5` from two sent letters would be arithmetically correct and
editorially dishonest, and the shape of the return value is what stops a screen
from rendering it as a headline.
"""

from __future__ import annotations

from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.replies.classify import NOT_ENGAGEMENT

#: §8.6: "once ≥ 200 letters have been sent".
MIN_SENT_FOR_A_RATE: Final = 200


#: `CAST(:user AS uuid) IS NULL` and not `:user IS NULL`, which looks
#: redundant and is not: with the bare parameter on both sides of the `OR`,
#: Postgres has nothing to infer the placeholder's type from in the `IS NULL`
#: arm and refuses the statement outright (`could not determine data type of
#: parameter $1`).
#:
#: The cast goes on **both** optional filters in this module, `threads`'
#: `:state` included. Comparing the parameter to a text column in the other arm
#: of the `OR` is *not* enough to infer it — `thread.state` is a text column and
#: the unparameterised form still fails, because the planner resolves `$n IS
#: NULL` before it has unified the two arms. The queries elsewhere in this
#: codebase that write a bare `:x IS NULL` either pass a typed value every time
#: or sit inside a comparison that supplies the type positionally; a filter
#: whose common case is `None` cannot rely on either, and the failure is a 500
#: on the first unfiltered list request rather than something a type checker
#: sees. So: cast every nullable filter parameter here, without exception.
_COUNTS = text(
    """
    WITH sent AS (
        SELECT count(*) AS n
          FROM outbox
         WHERE state = 'sent'
           AND (CAST(:user AS uuid) IS NULL OR user_id = CAST(:user AS uuid))
    ),
    inbound AS (
        SELECT m.classification, count(*) AS n
          FROM message m
          JOIN thread t ON t.thread_id = m.thread_id
         WHERE m.direction = 'inbound'
           AND (CAST(:user AS uuid) IS NULL OR t.user_id = CAST(:user AS uuid))
         GROUP BY m.classification
    )
    SELECT (SELECT n FROM sent) AS sent,
           coalesce((SELECT json_agg(json_build_object('class', classification, 'n', n))
                       FROM inbound), '[]'::json) AS inbound
    """
)


def reply_rate(session: Session, user_id: str | None = None) -> dict[str, Any]:
    """§11.9's north star, with the denominator and the honesty attached.

    The numerator is **messages a person wrote**: inbound rows whose class is
    not in `NOT_ENGAGEMENT`, not `unclear`, and not yet unclassified. An
    `unclear` is excluded for the same reason an out-of-office is — nobody has
    established that it is engagement — and both it and the unclassified count
    are reported separately, so a rise in either reads as a classifier problem
    or a queue backlog rather than as a change in the reply rate.

    Only `NOT_ENGAGEMENT` appears in `excluded_from_numerator`, and that is a
    distinction rather than an inconsistency: those two classes will never be
    replies, while an `unclear` or an unclassified row may yet become one when
    a person or the next tick reads it.

    `rate` is `None`, not `0.0`, below §8.6's threshold. The difference is the
    whole point: `0.0` is a measurement and `None` is "not earned yet".
    """
    row = session.execute(_COUNTS, {"user": user_id}).mappings().one()
    sent = int(row["sent"] or 0)
    by_class: dict[str, int] = {
        str(entry["class"] or "unclassified"): int(entry["n"]) for entry in (row["inbound"] or [])
    }

    #: Three exclusions, and the third is the one a reader does not expect:
    #: a row whose `classification` is NULL has not been read yet. It sits in
    #: the window between `thread.store` and the `reply` work item, and
    #: counting it is the corruption §11.9 names — an out-of-office is an
    #: out-of-office whether or not the classifier has got to it, so an
    #: unclassified row in the numerator makes the north star rise with poll
    #: latency. It is reported as `unclassified`, which is a queue depth.
    excluded_classes = set(NOT_ENGAGEMENT) | {"unclear", "unclassified"}
    engaged = sum(n for klass, n in by_class.items() if klass not in excluded_classes)
    excluded = {k: n for k, n in by_class.items() if k in NOT_ENGAGEMENT}
    earned = sent >= MIN_SENT_FOR_A_RATE

    return {
        "sent": sent,
        "replies": engaged,
        "by_class": dict(sorted(by_class.items())),
        "excluded_from_numerator": dict(sorted(excluded.items())),
        "unclear": by_class.get("unclear", 0),
        "unclassified": by_class.get("unclassified", 0),
        "rate": round(engaged / sent, 4) if earned and sent else None,
        "earned": earned,
        "threshold": MIN_SENT_FOR_A_RATE,
        "why_not_earned": (
            None
            if earned
            else (
                f"§8.6 reports a reply rate once ≥ {MIN_SENT_FOR_A_RATE} letters have "
                f"been sent; {sent} have. The counts above are real and the ratio is not."
            )
        ),
    }


def threads(
    session: Session,
    user_id: str,
    *,
    state: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """S5's thread list — "threads, replies, bounces, and the referral graph".

    Ordered to put what needs a person first: `unclear` before anything else
    (the same discipline M8 applied to `uncertain` rows), then by recency. A
    list ordered purely by time buries the one row the system has admitted it
    could not read.

    `referrals` counts what this conversation **produced** — see the comment on
    the subquery, and `graph()` for the edges themselves.
    """
    rows = session.execute(
        text(
            """
            SELECT t.thread_id, t.state, t.last_event_at, t.snooze_until,
                   p.name AS person_name, p.person_id,
                   c.name AS company_name,
                   (SELECT count(*) FROM message m
                     WHERE m.thread_id = t.thread_id AND m.direction = 'inbound') AS inbound,
                   (SELECT m.classification FROM message m
                     WHERE m.thread_id = t.thread_id AND m.direction = 'inbound'
                     ORDER BY m.received_at DESC LIMIT 1) AS last_class,
                   -- **Referrals this conversation produced**, not referrals
                   -- that produced this conversation. `referral.chain` writes
                   -- the event against the person who was *referred*, so
                   -- `e.person_id = t.person_id` counts the arriving edge, and
                   -- on the thread where somebody actually referred a
                   -- colleague it is always zero — which made the one visible
                   -- signal that a conversation paid off read 0 on exactly the
                   -- conversations that paid off. The referrer is in the
                   -- payload, so that is what this joins on.
                   (SELECT count(*) FROM outreach_event e
                     WHERE e.user_id = t.user_id AND e.type = 'referral'
                       AND e.payload ->> 'referred_by_person_id'
                           = CAST(t.person_id AS text)) AS referrals
              FROM thread t
              JOIN person p ON p.person_id = t.person_id
              LEFT JOIN affiliation a ON a.person_id = p.person_id AND a.valid_to IS NULL
              LEFT JOIN company c ON c.company_id = a.company_id
             WHERE t.user_id = CAST(:u AS uuid)
               AND (CAST(:state AS text) IS NULL OR t.state = :state)
             ORDER BY (SELECT m.classification FROM message m
                        WHERE m.thread_id = t.thread_id AND m.direction = 'inbound'
                        ORDER BY m.received_at DESC LIMIT 1) = 'unclear' DESC,
                      t.last_event_at DESC
             LIMIT :limit OFFSET :offset
            """
        ),
        {"u": user_id, "state": state, "limit": limit, "offset": offset},
    ).mappings()
    return [
        {
            "thread_id": str(r["thread_id"]),
            "state": r["state"],
            "person_id": str(r["person_id"]),
            "person_name": r["person_name"],
            "company_name": r["company_name"],
            "inbound": int(r["inbound"] or 0),
            "last_class": r["last_class"],
            "referrals": int(r["referrals"] or 0),
            "last_event_at": r["last_event_at"].isoformat() if r["last_event_at"] else None,
            "snooze_until": r["snooze_until"].isoformat() if r["snooze_until"] else None,
        }
        for r in rows
    ]


def graph(session: Session, user_id: str, *, limit: int = 200) -> dict[str, Any]:
    """The referral graph — §11.4's "the graph is the asset; the list is not".

    Edges only, with both endpoints named. Rendered by nothing yet: S5's
    detail view is specified and M9 ships the data behind it, which
    `docs/milestones/m9-exit-report.md` states rather than implying a screen
    exists. The route is here because the claim "every referral edge raises the
    value of the whole dataset" is checkable only if the edges can be read.
    """
    rows = session.execute(
        text(
            """
            SELECT e.event_id, e.occurred_at, e.payload, e.person_id AS to_person,
                   p.name AS to_name
              FROM outreach_event e
              LEFT JOIN person p ON p.person_id = e.person_id
             WHERE e.user_id = CAST(:u AS uuid) AND e.type = 'referral'
             ORDER BY e.occurred_at DESC
             LIMIT :lim
            """
        ),
        {"u": user_id, "lim": limit},
    ).mappings()
    edges = [
        {
            "at": r["occurred_at"].isoformat() if r["occurred_at"] else None,
            "from_person_id": (r["payload"] or {}).get("referred_by_person_id"),
            "from_name": (r["payload"] or {}).get("referred_by_name"),
            "to_person_id": str(r["to_person"]) if r["to_person"] else None,
            "to_name": r["to_name"],
            "company_id": (r["payload"] or {}).get("company_id"),
            "warrant_fact_id": (r["payload"] or {}).get("warrant_fact_id"),
            "trigger": (r["payload"] or {}).get("trigger"),
            "confidence": (r["payload"] or {}).get("confidence"),
        }
        for r in rows
    ]
    return {
        "edges": edges,
        "count": len(edges),
        "people_reached_by_referral": len({e["to_person_id"] for e in edges if e["to_person_id"]}),
    }
