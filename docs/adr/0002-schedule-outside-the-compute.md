# ADR-0002 — The schedule lives outside the compute

- **Status:** accepted
- **Date:** 2026-12-07
- **Closes:** Appendix F **G1** (`docs/00` G1 — "Resolve before M0, because it
  changes the worker's entry point")
- **Implements:** §7.2 B1 — the control plane

## Context

Ingestion was scheduled *inside* a free Hugging Face Space. Free Spaces sleep
after inactivity, so the scheduled jobs never ran, the database was populated
once by hand, and everything downstream served stale data without saying so.
`docs/00` ranked this first because it is the defect that makes every other
component's freshness claim untrue.

`docs/00` G1 listed three options. This records the choice and the two
properties that decided it.

## Decision

**GitHub Actions cron → authenticated `POST /tick`.** The scheduler is outside
the process it drives, and waking the compute is a *side effect of the request*
rather than a thing anybody has to arrange.

Rejected: `pg_cron` + `pg_net` (moves scheduling into the database, away from
the code that must be replayed and tested, and makes the work loop invisible to
`margin replay`); a keep-alive pinger (fights the platform, and proves liveness
rather than progress).

## Why these two properties and not cost

- **Liveness is not progress.** A pinger keeps the Space awake; it does not
  advance a queue. `POST /tick` returns a *work summary*, so "the system is
  alive" and "the system is getting work done" are the same observation. §9.4's
  `No successful tick in 2 h` alert is only meaningful because of this.
- **The granularity floor is 5 minutes and we need 20.** GitHub's cron minimum
  would be a problem for a system wanting second-level scheduling. §7.4's
  cadences are hourly-to-weekly, so a 20-minute tick is 3× faster than the
  fastest source needs.

## Consequences, including the two that cost something

1. **`/tick` must be idempotent and bounded, forever.** Two overlapping ticks
   must never double-process an item. This is guaranteed by `FOR UPDATE SKIP
   LOCKED` leasing (§7.11), not by assuming the cron does not overlap — GitHub
   gives no such assurance and delays runs under load.
2. **A public endpoint now exists and must be protected.** Bearer token,
   constant-time comparison, no information in the error body, and the token is
   never in the repository (§0.4).
3. **GitHub Actions cron is best-effort.** Scheduled runs are delayed or dropped
   during platform load, so the tick is `*/20` with a budget, and the system is
   designed to be *late*, never *wrong*: `not_before` and leases mean a skipped
   tick costs freshness and nothing else.
4. **Budget:** 72 ticks/day × ~20 s ≈ 720 min/mo of the free 2,000 (§9.2),
   64 % headroom, with the nightly backup job inside the same allowance.
