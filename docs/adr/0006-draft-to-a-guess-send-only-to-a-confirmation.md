# ADR-0006 — Draft to a guessed address, send only to a confirmed one

- **Status:** accepted
- **Date:** 2026-12-13
- **Diverges from:** M8's single rule that a draft is "only queued for a person
  the outbox would in fact accept" (`generate/routes.py::_TOP_CANDIDATES`)
- **Keeps:** §7.10's sending rule unchanged. `deliver.guard.SENDABLE_STATUSES`
  is still `("confirmed", "inferred")`, and the outbox, the guard and the send
  handler read only that.
- **Cited by:** `margin/deliver/guard.py` (`DRAFTABLE_STATUSES`),
  `margin/listing.py`, `margin/generate/routes.py`, `margin/generate/store.py`,
  `margin/deliver/outbox.py`, `web/src/screens/s4-review/ReviewScreen.tsx`,
  `tests/test_adr6_guessed_addresses.py`

## Context

M8 tied drafting to sending with one constant: the list only tiered, and
`POST /queue/fill` only drafted for, a founder with a `confirmed` or
`inferred` address. Inside the suite that rule is invisible, because every
fixture founder gets a confirmed address.

On real data it means the product writes nothing. M2's measured cohort was 148
founders: 1 confirmed, 147 guessed, 0 inferred. Port 25 is closed on most
networks and 87 of 100 domains sit on providers that answer every RCPT the
same way, so the waterfall ends at `guessed` (a name pattern plus a live MX)
for nearly everyone. The committed seed (`data/seed/`) repeats the result:
after the address stage, 247 of 250 founders have an address, and all 247 are
guesses. With M8's rule, every one of those rows was `thin` (collapsed by
default) and the queue stayed empty. The brief's first question, whether the
whole flow runs end to end on a real sample, got the answer no.

`docs/04` §6 had already drawn the line elsewhere: `probable` (the schema's
`guessed`) is usable "with the risk shown in UI". M8 chose to be stricter, for
a reason that still holds. A wrong guess bounces, and §7.10 prices a bounce in
sender reputation, which degrades every later letter from that mailbox.

## Decision

Split the one rule into two.

1. **Drafting** reads `guard.DRAFTABLE_STATUSES = ("confirmed", "inferred",
   "guessed")`. The list tiers a guessed-only founder on their evidence,
   queue fill picks them, and a draft is written.
2. **Sending** still reads `guard.SENDABLE_STATUSES`. Nothing in
   `deliver/` changed. Approving a letter whose only address is a guess
   returns 409. The reason is still `no_address`, and the detail now says
   which case it is: "a pattern guess that nothing has confirmed".
3. **The risk is shown before approval, not discovered at it.**
   `GET /list` adds `sendable` beside `has_address`. `GET /draft/{id}` adds
   `recipient.address` with its status and `sendable`. The review screen
   shows the address with a `guessed` pill and the reason, and swaps
   "Approve & send" for "Copy letter" (`c`). Someone who has confirmed the
   address themselves can then send the letter from their own mail, with its
   bindings and checks intact.

`unverifiable` stays out of both sets. A provider that accepts every RCPT
says nothing about the mailbox, so a letter drafted to one has nowhere to go.

## Consequences

- The real sample runs end to end: seed, address stage, résumé, scored list
  with tiers, drafts, gates, review. The only step that stops is sending to a
  guess, and it stops on purpose.
- Drafts cost model tokens. Under `COMPOSE_PROVIDER=groq`, `quota_ledger`'s
  `groq_tokens` cap still bounds what a guessed-only draft can spend, exactly
  as it does for any other draft.
- Not done here, and recorded as open in `docs/23`: a way for the user to
  confirm an address they have checked themselves. `email_candidate` is
  corpus-wide, not per user. If one user could promote a guess to
  `confirmed`, every other user's letters would go to that address too. Doing
  this properly needs a per-user confirmation table, which is a schema change
  that should get its own ADR.
