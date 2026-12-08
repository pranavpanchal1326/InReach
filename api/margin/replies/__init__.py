"""M9 — the reply loop (§11.4).

Replies were a **dangling dependency** rather than a missing screen: §7.13
fits ranking weights "against reply outcomes", §8.6 reports a reply rate, and
until this package nothing in the system collected a reply. Two numbers the
blueprint quotes were therefore unobtainable, and a third — the referral graph
§11.4 calls "the asset" — had a table (`outreach_event`) and no writer.

Six modules, in the order a reply moves through them:

| | Module | What it owns |
|---|---|---|
| 1 | `inbox` | the provider. `Inbound`, the `Inbox` protocol, Gmail's `history`/`get`, and a `Mailbag` whose source is a directory of `.eml` files |
| 2 | `thread` | **the match, and the privacy boundary.** `In-Reply-To`/`References` against our own sent ids, never the subject — and an inbound that matches nothing is discarded unread rather than stored |
| 3 | `classify` | nine classes — §11.4's seven, plus `bounce` and `unclear`, which are abstentions from the taxonomy rather than members of it (migration 0010 argues it). Headers before prose, because RFC 3834 is evidence and not inference |
| 4 | `actions` | §11.4's action table, one function per class, so the table is code |
| 5 | `referral` | the chain: extract → resolve or create → affiliate → edge → a warranted draft |
| 6 | `stats` | the reply rate, with `auto_reply` excluded from the numerator |

`routes` is the HTTP surface over all six and is not a stage: five routes,
four of them the user's and one the operator's, of which Appendix C had
already specified two.

**The one property this package exists to protect.** §11.4 gives `auto_reply`
a row of its own and a reason: "counting an out-of-office as a reply corrupts
every downstream metric and every fitted prior in §7.13." So an
out-of-office must fail to be a reply in *four* separate places — it must not
mark the thread `replied`, must not write an `outreach_event`, must not enter
`stats.reply_rate`'s numerator, and must not stop a follow-up. Doing it in one
place and calling it done is how the number silently drifts, which is why
`actions.apply` is a table and not a chain of `if`s.
"""

from __future__ import annotations
