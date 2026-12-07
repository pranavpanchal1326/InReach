# ADR-0004 — Careers-page extraction is demand-driven, not corpus-wide

- **Status:** accepted
- **Date:** 2026-12-07
- **Closes:** Appendix F **G4** ("Careers-page extraction undesigned — **Open,
  blocks M1**")
- **Implements:** §7.4 — the `extract` stage

## Context

Appendix F has carried G4 as *blocking M1* since the audit. The gap is real: two
of §7.3's predicates — `has_open_role` and `is_hiring` — can only come from a
company's own site, and no extractor was designed for it. The `extract` work
kind sat in `handlers.UNIMPLEMENTED`.

Reading the gap as "M1 must crawl 150k careers pages" is what makes it blocking.
Four numbers say that reading is wrong.

**The politeness budget.** §7.4 sets a per-host page ceiling and a 2-second
default delay with a burst of 3. 150k companies on 150k distinct hosts at one
page each, inside a 20-minute tick (ADR-0002) with a budget-bounded fetch loop,
is somewhere around a year of ticks. The constraint is not bandwidth; it is that
being polite to 150k strangers takes 150k polite intervals.

**The hit rate.** A careers page exists at a guessable path on a minority of
company sites, and a minority of those list roles in a form a parser can read
without a per-site rule. Most of the 150k fetches would return a marketing page,
a JavaScript shell, or a 404.

**The decay rate.** An open role is the most perishable fact in §7.3's
vocabulary. A role scraped in January and cited in June is worse than no fact:
it is a letter telling a founder about a vacancy they filled five months ago,
which is the §11.8 failure — a claim the recipient knows to be false.

**The demand.** §1's ranking exists to pick a few dozen companies a week to
write to. Facts about the other 149,950 are never read. Extracting a perishable
fact for a company nobody will write to is work whose output is guaranteed to
expire unused.

## Decision

**`extract` is wired, registered, and demand-driven: it runs for a company that
ranking has already selected, not for the corpus.**

Concretely, as of M1:

1. The `extract` handler exists in `margin/handlers/data.py` and is removed from
   `handlers.UNIMPLEMENTED`. It completes with `extracted: 0`, a count of
   documents awaiting an extractor, and a pointer to this ADR.
2. It is **not** a `failed` row. §9.11's rule — a kind nobody implements must
   land in `failed` with its milestone named — is about an unbuilt stage. A
   wired stage with an empty queue is a different condition and an operator
   needs to tell them apart; `handlers/__init__.py` says so.
3. All four M1 sources parse inside their adapter. A CSV row, a JSON object and
   an RSS item are already structured, so for them there is no document-level
   step between landing and facts, and `extract`'s queue is legitimately empty
   rather than neglected.
4. The careers-page fetch itself belongs **behind M2's ranking**, enqueued per
   selected company with a short freshness window, so a role is read days before
   it is cited rather than months.

Rejected alternatives:

- **Crawl all 150k now.** Fails the politeness budget by roughly two orders of
  magnitude, and produces mostly-expired facts for companies nobody reads.
- **Leave `extract` unimplemented.** Keeps G4 blocking for no benefit, and
  leaves a declared stage in §7.1's DAG that fails whenever anything enqueues
  it — making the queue's error state untrustworthy for everything else.
- **Buy a jobs dataset.** §0.4: no paid API keys.
- **Scrape an aggregator.** §0.4: no LinkedIn, no Wellfound. The ToS judgement
  is the point, not an obstacle to route around.

## Consequences

1. **G4 stops blocking M1 and becomes an M2 design item.** The gap was never
   that the extractor was hard; it was that nothing had decided *when* it should
   run. That decision is made here.
2. **`has_open_role` and `is_hiring` stay in the vocabulary, mostly unfilled at
   M1.** `is_hiring` does arrive for YC companies, because YC's public index
   carries the flag — so the predicate is exercised rather than theoretical, on
   232 companies. `has_open_role` lands nothing at M1 and the exit report says
   so in its own words rather than letting a zero speak for itself.
3. **The fetcher is ready for it.** `margin/ingest/fetch.py` already does the
   hard parts — robots with a 24-hour cache, `Content-Signal` enforcement, a
   per-host token bucket, a per-host daily ceiling in `quota_ledger`, one DNS
   resolution pinned to the connected address, every redirect hop re-checked, a
   streamed byte cap. What M2 adds is the decision about *which* page, not the
   machinery to fetch it safely.
4. **A perishable fact needs `valid_to`, and the ledger already has it.** When
   the extractor is built, an open role should land with a `valid_to`, so that
   an unrefreshed role expires on its own instead of needing a sweep to retract
   it. §7.3's bitemporality makes that free; it is worth saying now so the
   extractor is not designed without it.

## What would change this decision

- A freely licensed, ToS-compatible bulk source of Indian job postings, which
  would make corpus-wide coverage affordable and turn this into an ordinary
  ingest source rather than a per-company fetch.
- A ranking stage that selects thousands rather than dozens a week, which would
  change the arithmetic enough to reconsider a background crawl of the selected
  set's long tail.
