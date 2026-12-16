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

# E5 and E3 — M5 and M6

| File | What it is |
| --- | --- |
| `e5_profile_*.json` | Résumé field extraction, per-kind P/R/F1 over `eval/e5_resumes.json`. The first run scored micro F1 **0.883** and named five extractor defects; all five were fixed and the set now scores **1.000**, which the report itself flags as *saturated* — it has stopped discriminating. **Read the bias note before citing it**: the labeller and the extractor's author are the same person. |
| `e3_golden_*.json` | The 40-draft golden set, run and diffed. 19 sendable, 21 refused by the Don't-Send gate, 57 bindings. |
| `m5_*.json` · `m6_*.json` | `tools/m5.py report` and `tools/m6.py report` — the milestone exit tests as the CLIs measure them, against one user's live rows. Not evals: no labelled set, no metric, no threshold. Both carry `vacuous` so a run that examined nothing cannot read as a pass. |

**The two `m5_`/`m6_` artefacts predate the E1 → E5 rename and still name
`eval/e1_profile.py` inside.** They are left exactly as emitted. Unlike the
profile result above they cannot be re-run: they describe one user's rows in a
database that no longer exists, so a fresh run would be a different record
wearing the same filename, and the broken path is the cheaper defect. The rule
these two follow is the one worth stating: **re-run what is reproducible,
annotate what is not, and edit neither.**

**The profile eval is E5, and it was called E1 first.** Not a slip: §10.2's M5
criterion says "E1 field-level F1 ≥ 0.90" and docs/09's table numbers E1 as
résumé → facts, so E1 was what the criterion asked for. But §8.2 gives E1 to
the 120-query graded-relevance retrieval set, which needs human judges and
still does not exist. The repository has two incompatible E-schemes; §8.2's is
operative, because every eval built so far follows it, and §8.2 carries the
full note. The result file here was **re-run** under the new name rather than
renamed, so its `eval` field and the harness agree — it was never committed
under the old name, so there was no record to preserve and nothing is being
quietly rewritten. Had it been committed, it would have kept its old name.

`eval/e3_golden.json` is the golden set itself, not a result — it is the
committed baseline `python eval/e3_golden.py` diffs against.

**E3's first version compared `fact_id`, and every run reported all forty
drafts as drifted.** `fact_id` is `sha256(predicate|subject|object|source_url)`
and `subject` is an `entity_id`, which is a fresh UUID in every rebuilt
database — so the ids were per-run by construction. The set now compares
`predicate:canonical(object)`, which is what "the same fact" means across two
builds of the same corpus, and keeps the raw id beside it for inspection.

The flag was checked against a deliberate perturbation (`MAX_PER_PREDICATE`
2 → 1): 7 binding differences, 18 selection differences, `FAIL`. An eval that
cannot fail is not an eval.

## M11 — the perimeter and the image

| File | What it is |
| --- | --- |
| `m11_20261216T070058Z.json` | **The exit test.** `tools/m11.py exit-test --test-db … --web` on `7949935` with no uncommitted tracked changes: a freshly built image, booted beside the compose database, probed over HTTP. 6/6 clauses, suites green. `docs/milestones/m11-exit-report.md` reads from this one. |
| `m11_20261216T064629Z.json` | The first run, on `ee65ff5`. Every clause passed, and it is kept because of what passing hid: its lockfile section lists `opentelemetry-api` under `installed_but_not_pinned`, which the drill did not yet count as a failure. The report's §5.1 is this file. |
| `m11_20261216T065509Z.json` | The fix, run before it was committed (`tracked_changes_uncommitted: true`): the lock install now `--no-deps` with `pip check`, nothing unpinned, and the Docker test running instead of skipping. |

The `live` half of the lifetime-cap clause reads `people_ever_written_to: 0` in
all three. Nothing has been sent, so it is true of nobody; the suite is the
evidence for the cap.
