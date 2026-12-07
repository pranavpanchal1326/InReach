# Soak reports — which one to read

Each file is one run of `ops/soak.py` against a real Postgres and a real
uvicorn. The report is the artefact; the log beside it is stdout.

**Canonical for M0 exit test 1:**

| File | What it is |
| --- | --- |
| `m0_soak_canonical.json` | 216 ticks — the full 72 h sequence at `*/20`, compressed to 1 s spacing. The exact command `.github/workflows/ci.yml` runs. 12/12. |
| `m0_soak_eviction_natural.json` | 30 ticks at 10 s with `LEASE_SECONDS=5`, so leases expire because time passed rather than because the harness aged them. 12/12, `lease_expiries_forced: 0`. |

Read both. The first covers the sequence, the second removes the one
intervention the first depends on.

## The earlier reports claim more than they proved

`m0_soak_20261206T193215Z`, `m0_soak_20261206T193254Z`,
`m0_soak_20261206T194745Z` and `m0_soak_wallclock` were produced **before** the
harness's eviction injection was fixed. Two of them say `PASS` with `10/10`.

Those ten checks were not ten. The harness killed the worker 0.5 s after
posting a tick, and the probe handler is fast enough that a four-item tick had
already finished — so the kill landed on an *idle* worker, no lease was ever
left behind, and `lease_recovery_ran_after_an_eviction` passed over a run in
which §7.11's recovery code never executed. Every item in those runs has
`attempts = 1`, which is the proof.

So read their verdicts as **nine checks and one that could not fail**, and do
not cite them for anything about eviction or lease recovery.

They are kept rather than deleted for two reasons. `m0_soak_wallclock.json` is
the run that *caught* the defect — it is the only pre-fix report that says
`FAIL`, because it was the first run configured so that a lease could expire on
its own, which made the vacuous check finally testable. And a results directory
that only ever contains passing runs is a results directory somebody has been
tidying.

`docs/milestones/m0-exit-report.md` has the full account.

## Reading a report

- `coverage.compressed` — `true` means ticks were spaced closer than 1,200 s.
  The run then covers the control plane's logic over the tick sequence, not its
  endurance over elapsed hours.
- `coverage.lease_expiry_simulated` — `true` means the harness back-dated
  leases because the configured lease could not expire within the run. The
  recovery code still ran; the clock did not make it run.
- `totals.items_done_reported` **below** `items_processed_distinct` is expected
  on any run with evictions: the work committed, and the HTTP response
  reporting it died with the process. The two being equal on a run with
  `evictions_attempted > 0` means no eviction landed mid-answer.

---

# M2 — the founder-email waterfall

| File | What it is |
| --- | --- |
| `m2_exit_test_20261207T125504Z.json` | M2's four exit criteria with the evidence for each, plus the full measurement: the six-status distribution per candidate and per founder, **broken down by mail provider**, the provider mix of the cohort's 100 domains, and both cost routes dated 2026-12-07. 4/4. |

Read it with `docs/milestones/m2-exit-report.md`, and read two caveats before
any number in it:

1. **`inferred` and `bounced` are 0 by construction, not by measurement.** No
   `RCPT TO` was performed — outbound port 25 is blocked on the machine this
   ran on, as `docs/21` point 3 predicts. The two statuses that only a live
   mail server can produce were unreachable, so their zeroes say nothing about
   how rare they are. `domains_by_catch_all` is `unknown` for all 79 probed
   domains for the same reason.
2. **`collectors.git_commit.could_not_run: 100`** means GitHub refused the run
   with a 403: the unauthenticated 60-requests-an-hour budget was already
   spent. That is the honest reading of a `found: 0` on that route, and the
   reason the collector reports `ran: false` rather than "no org corroborated"
   is itself a fix this milestone made.

The number worth taking from the file is `rcpt_signal_available`: 87 of the
cohort's 100 domains are behind a mail provider that answers identically for a
real mailbox and an invented one, and 4 are not.
