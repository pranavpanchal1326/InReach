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
