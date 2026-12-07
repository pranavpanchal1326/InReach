# ADR-0001 — The sector taxonomy is a hand-built 3-level `ltree`, not NIC 2008

- **Status:** accepted
- **Date:** 2026-12-07
- **Closes:** Appendix F **G3** ("Sector taxonomy undefined — **Open — blocks M0**")
- **Touches:** `company.sector ltree`, `domain_fit` (§7.7), retrieval filters (§7.6)

## Context

`company.sector` is an `ltree` in Appendix B and is load-bearing twice over: it
filters stage-1 retrieval and it feeds the `domain_fit` ranking feature. It
appears in the **first** migration, so the choice cannot be deferred past M0
without a later rewrite of a column that every downstream index depends on.

Two candidates were on the table.

**NIC 2008** (National Industrial Classification, the MCA/DPIIT standard).
Five levels, ~1,300 leaf classes, and the one taxonomy our own sources already
speak: DPIIT recognition records and MCA filings both carry NIC codes, so
population would be free for a large slice of the corpus.

**A hand-built 3-level tree**, ~12 roots and ~120 nodes, written for the Indian
startup market.

## Decision

A hand-built 3-level `ltree`, seeded from `api/margin/taxonomy.py`, with the
source NIC 2008 code **retained verbatim** on the originating `fact` row rather
than thrown away.

## Why

1. **NIC 2008 classifies the wrong thing.** It is an industrial classification
   built for establishment surveys. A B2B devtools company, a vertical SaaS
   company for clinics, and a consumer fintech all land in `62 — Computer
   programming, consultancy and related activities`, which is precisely the
   distinction `domain_fit` exists to make. A taxonomy that cannot separate the
   companies our user is choosing between caps that feature's accuracy at
   whatever the within-class variance happens to be, silently — the failure mode
   `docs/00` G3 already names.
2. **Depth has to match the ranking question.** `domain_fit` asks *"has this
   person's company got work shaped like what you can do?"*, which is a
   three-step question — arena, model, segment (`fintech.lending.sme`). NIC's
   five levels spend their resolution on manufacturing process detail and its
   top level spends it on sector-of-economy, so neither end is usable as-is.
3. **The cost is known and small.** ~120 nodes is half a day (`docs/00` G3's
   own estimate), it is a one-time cost, and it is reviewable by a human in one
   sitting — which a 1,300-class external standard is not.
4. **Nothing is lost.** The NIC code stays on the `fact` row that carried it,
   with its `source_id` and `evidence_span` intact, so a later decision to map
   to NIC, or to publish NIC codes, costs a join and not a re-ingest. Appendix B
   §7.3's "nothing is ever updated" ledger makes that safe.

## Labelling policy for multi-sector companies

`company.sector` is **one** path — the arena the company sells into, not the one
it is built with. Stripe is `fintech.payments.*`, not `devtools.*`, because the
buyer decides the arena. Secondary arenas are `fact` rows with predicate
`operates_in_sector`, which means they are cited, dated, retractable and
queryable, and they do not multiply the `ltree` column into an array whose
semantics nobody can state.

A company we cannot place lands on its deepest confident ancestor
(`fintech` alone, never `fintech.unknown.unknown`). `ltree` prefix matching
makes a partial path useful rather than wrong, and **abstention is already the
architecture** (`docs/05`).

## Consequences

- `sector` is `ltree NOT NULL` with a `GiST` index, and a `CHECK` that the path
  depth is between 1 and 3.
- The seed list is code (`taxonomy.py`), versioned, and asserted against the
  depth constraint by a unit test — so a bad node fails CI rather than a query.
- Any change to the tree is a forward-only migration plus a rescore, because
  `candidate_score` is a function of `sector`. This is the cost of the decision
  and it is why it is made once, at M0.
