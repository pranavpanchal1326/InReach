# M0 — Foundations: exit report

> M0 Foundations — `/tick` runs unattended 72 h · backup green and restored
> once · CI design gate · Alembic + Appendix B diff job
>
> — BLUEPRINT.md §10.2

**Verdict: the four exit tests pass.** One of them passes with a stated limit
rather than unconditionally, and that limit is in §Exit test 1 below rather than
in a footnote, because the whole value of an exit test is that it is not
negotiated after the fact.

M0 is the milestone with no user-visible output. Everything it builds is load
bearing for every milestone after it, which is why §10.2 gives it four tests
and no screens. What follows is what was built, what was measured, and what the
measurement does not cover.

Date: 2026-12-06 / 07. Postgres 16 with `pgvector`, `ltree`, `pg_trgm`.

---

## 0 — Two gaps had to close first

§10.2's M0 row is not the first thing that had to happen. Appendix F lists G3
(no sector taxonomy) as **blocking M0**: `company.sector` is `ltree NOT NULL`,
so a schema cannot exist until the tree does. G1 (nothing schedules the work)
blocks `/tick` for the same kind of reason — an endpoint nobody calls is not a
control plane.

Both are now decisions on the record rather than absences:

| | Decision | Record |
| --- | --- | --- |
| G3 | A hand-built 3-level `ltree` (`arena.model.segment`), 263 paths, frozen in migration 0001. **Not** NIC 2008. | [ADR-0001](../adr/0001-sector-taxonomy.md) |
| G1 | GitHub Actions cron → authenticated `POST /tick`. Not pg_cron, not a keep-alive pinger. | [ADR-0002](../adr/0002-schedule-outside-the-compute.md) |

ADR-0001's reasoning in one line: NIC 2008 is an industrial classification, and
it cannot separate the companies `domain_fit` exists to choose between — a
D2C skincare brand and a contract manufacturer share NIC 20237. The NIC code is
kept on the originating `fact` row, so nothing is lost by not organising around
it.

---

## Exit test 1 — `/tick` advances work unattended

**What was built.** `api/margin/` — a FastAPI control plane whose only
scheduled entry point is `POST /tick`:

- **Leasing** (`work.py`) is §7.11's claim query verbatim: `FOR UPDATE SKIP
  LOCKED` inside an `UPDATE ... WHERE work_id IN (SELECT ...)`. Two concurrent
  ticks claim disjoint sets; neither blocks the other.
- **Idempotent enqueue** via `dedupe_key` and `ON CONFLICT DO NOTHING`, so a
  retried tick cannot duplicate work.
- **Bounded** by `budget_ms`, with `RESERVE_MS = 1500` held back and the batch
  size trimmed by an EMA of observed per-item cost. A tick returns inside its
  budget whether or not the queue is empty.
- **Recovery**: an item whose worker died is reclaimed when its lease expires,
  not lost. `attempts` and `BACKOFF_SECONDS = (0, 30, 120, 600, 1800)` bound
  the retries; `MAX_ATTEMPTS` sends an item to `dead` rather than looping.
- **Quota** (`quota.py`) puts the limit inside the `UPDATE ... WHERE` clause
  (`AND used + :n <= limit_val`), so two concurrent ticks cannot overspend a
  window between them. Admission is checked *before* claiming, so an item is
  never leased only to be refused.
- **Cadence** (`schedule.py`) lives inside the tick: a period-bucket
  `dedupe_key` means a nightly job is late when ticks are late, never run
  twice and never skipped. One cadence exists at M0: `retain` at 19:30 UTC.

**How it was measured.** 77 unit tests, then a soak that posts real HTTP to a
real uvicorn against a real Postgres, kills the worker mid-run, overlaps ticks,
and asserts ten properties afterwards.

Canonical run — `eval/results/m0_soak_canonical.json`, the exact command
`.github/workflows/ci.yml` runs:

| | |
| --- | --- |
| Ticks | 216 — the full 72 h sequence at `*/20` |
| POSTs | 249 (216 scheduled + 33 overlapping) |
| Items enqueued / processed distinct | 1,464 / 1,464 |
| Failed items | 0 |
| Evictions attempted / landed mid-tick | 5 / 5 |
| Leases left behind / recovered | 57 / **57** |
| Latency | p50 235 ms, p95 327 ms |
| Drift (first vs last decile) | 554.4 ms → 230.0 ms |
| Checks | **12 / 12 PASS** |

This run says `lease_expiry_simulated: true`, and that is not a footnote. At 1-second
spacing a 300-second lease cannot expire on its own, so the harness back-dates
the leases the dead worker was holding. The recovery code then runs for real —
57 leases left behind, 57 recovered — but the *clock* did not do the work. The
natural-expiry run below is what removes that intervention.

The twelve checks are the test, so they are named: every tick returned 200 ·
no item processed twice · everything enqueued was processed · no failed items ·
backlog drained · no expired leases left · health ok at the end · health never
degraded mid-run · latency did not drift · every eviction landed mid-tick · an
eviction left leases behind · lease recovery ran after an eviction.

The last three were one check until it was found to be passing vacuously; the
section below says how.

"No item processed twice" is not asserted by counting. `soak.processed.work_id`
is a **primary key**, so a double-processing raises a unique violation at the
moment it happens, in the worker, and the run fails. A check that can only be
satisfied by the database is worth more than one that compares two numbers I
computed.

### The limit, stated plainly

The 216 ticks ran at 1-second spacing, not 1200. **That is a test of the
control plane's logic over the full tick sequence, not of its endurance over 72
elapsed hours.** The report says so itself: `coverage.compressed: true`, with a
note naming what compression cannot reach — bearer-token expiry, connection-pooler
idle timeouts, slow memory leaks, and anything else whose clock is wall clock.

Because that is a real gap and not a quibble, a second run was made at
`--interval 10` against a separate database with `LEASE_SECONDS=5`, so that an
evicted worker's lease **expires naturally** instead of being back-dated by the
harness. Result:

| | `eval/results/m0_soak_eviction_natural.json` |
| --- | --- |
| Ticks | 30 at 10 s, `LEASE_SECONDS=5` |
| Evictions attempted / landed mid-tick | 5 / 5 |
| Leases left behind by those evictions | 16 |
| Leases recovered | **16** |
| Lease expiries forced by the harness | **0** |
| Items enqueued / processed distinct / failed | 720 / 720 / 0 |
| Checks | **12 / 12 PASS** |

16 leases left behind and 16 recovered, with nothing back-dated: the recovery
path in §7.11 ran because time passed, which is the thing the first run could
not show.

### The first attempt at this run failed, and it was right to

It failed on one check — `lease_recovery_ran_after_an_eviction` — and the
failure was in the harness, not the control plane. Recording it here rather
than quietly re-running is the point of an exit report.

Every one of the 865 items in that run had `attempts = 1`. No item had ever
been leased, lost and re-claimed, so §7.11's recovery code had never executed.
The harness killed the worker 0.5 s after posting a tick — but the probe
handler takes tens of milliseconds, so a four-item tick was over in ~200 ms and
the kill landed on an **idle** worker. There was nothing to recover.

The tell was a check that passed: `every_tick_returned_200`. A tick killed
while it is answering cannot return 200, so a run in which every tick returned
200 is a run in which no eviction ever landed. The harness had been asserting
the eviction's harmlessness and reading it as the eviction's survival.

Three changes, all in `ops/soak.py`:

1. **The queue is loaded before a chaos tick** (`--chaos-burst`, 120 items), so
   the tick is still draining when the kill arrives — after `work.claim`
   committed and before the leased items are completed. That window is the only
   place the lease matters.
2. **The eviction is verified, not assumed.** A chaos tick that still answers
   200 was not interrupted, and that is now a recorded fact. Chaos ticks are
   excluded from `every_tick_returned_200`, because an evicted worker is
   *supposed* to return nothing — which is also why `items_done_reported`
   (661) is lower than `items_processed_distinct` (720): the work happened, the
   response reporting it died with the process.
3. **One check became three**, because each can hold while the next fails:
   `every_eviction_landed_mid_tick` · `an_eviction_left_leases_behind` ·
   `lease_recovery_ran_after_an_eviction`. The single combined check is exactly
   what hid this.

The uncomfortable part is that `test_work_leasing.py` already covered lease
recovery as a unit, and passed throughout. A unit test proves the function
works when called. It cannot prove the system ever calls it. That is what a
soak is for, and this soak was not doing it.

What remains uncovered after both runs is the 72-hour duration itself. Closing
it requires `--interval 1200` against the deployed Space, which can only happen
once a Space exists; it is M1 work and is recorded as such. Nothing in M0 is
blocked on it, because the failures a long run finds are deployment failures,
not logic failures, and the logic is what M0 is responsible for.

---

## Exit test 2 — backup green and restored once

§9.9 is the one item in the blueprint where the failure is unrecoverable, so it
is the one place where "it ran" is not evidence.

**What was built.** `ops/backup.sh` takes a `pg_dump` custom-format dump and
writes a manifest beside it — live row counts per table, the dump's sha256, and
the Alembic revision. `ops/restore_drill.sh` restores into a scratch database
and asserts four things: the sha256 matches, every row count matches the
manifest, the revision matches, and the restored database is *usable* (an
`ltree` ancestor query returns, both extensions are present, the HNSW index
exists).

**The drill never reads the source database.** It reads the manifest and the
dump. A drill that compares the restore against the live system proves only
that two things agree today; it cannot catch a dump that silently stopped
containing a table a week ago, because the live system would be missing it too.

**How it was measured.**

| | |
| --- | --- |
| Dump | 18 KB, custom format, revision `0001` |
| Row counts | 34 tables, 358 rows, all matched |
| Restore | passed all four assertions |
| Negative test A | dump corrupted by one byte → **failed on sha256** |
| Negative test B | manifest edited to claim 264 `sector_node` rows → **failed on the count** |

Re-run after M1's migrations landed, to check the drill tracks the schema
rather than a snapshot of it: dump at revision **`0003`**, 34 tables compared
(288 rows), `raw_document` excluded by design, and all four assertions green
again — including `schema revision is 0003, as the manifest says`. The revision
assertion is the one that would have caught a dump taken against a database the
migrations had moved past.

Both negative tests matter more than the positive one. A drill that cannot fail
is a drill that is not running, and the only way to know which one you have is
to break it on purpose.

`ops/prune_backups.sh` keeps 7 daily and 4 weekly, and **refuses to delete
anything if the keep set would be empty** — the failure mode of a pruner is not
keeping too much.

`raw_document` is deliberately excluded from the dump (§9.9); the drill knows
that and does not count it as missing.

**What is not covered.** The CI drill restores into a service container, which
is not §9.9's "scratch Supabase project". A container does not prove the restore
*target's* credentials, extensions and quota exist — which is the one thing a
real monthly drill adds. `.github/workflows/backup.yml` says this in a comment
at the service definition rather than leaving it to be discovered.

---

## Exit test 3 — `tokens.css` and the CI design gate

**What was built.** `web/scripts/gate.mjs` runs all five of §6.6's rules.
Two are enforced at M0 — they need only `prototype/tokens.css`. Three need the
application, which lands at M6, and each of those is **blocked on a precondition
the runner checks**:

| Rule | M0 status | Tripwire |
| --- | --- | --- |
| 1 stylelint — the ban list | **enforced** | — |
| 2 a11y — axe on every screen story | blocked | `web/src` or `web/stories` existing |
| 3 contrast — every pair against §3.9's floor | **enforced** | — |
| 4 budgets — size-limit on route bundles | blocked | `web/src` existing |
| 5 visual — per-screen diff, both themes | blocked | `web/src` or a Playwright config |

The tripwires are the point. The moment the application exists the precondition
stops holding and the gate goes **red demanding the rule be implemented**. A
deferred CI rule with no tripwire is a rule that never arrives, and §1.3 names
exactly that failure mode.

**The gate found real defects.** This is the part worth recording, because a
gate that passes on its first run has usually been written to.

*In the design system (2):*

1. `--text-3` was **3.66:1** on `--elevated` — below the 4.5:1 floor §3.3
   claims it exceeds. Fixed by solving for the smallest lightness change that
   clears it: `#6E737C → #7E838D` (dark), `#797F87 → #6B7178` (light), both
   4.61:1 worst case. The old values were not deleted — they were promoted to a
   new `--border-control` token, where 3:1 is the applicable floor and they
   pass.
2. Three of the four contrast ratios §3.3 published had **never been
   measured**. Measured: 17.90 / 5.86 / 4.00 / 6.00 against a published 17.1 /
   7.4 / 4.8 / 6.2. BLUEPRINT.md now carries the measured values and says they
   are measured; Appendix F gained **G25** so the class of error is on the
   record rather than quietly patched.

*In the prototype (7):* a `#fff` literal, `font-size: 10px`, four off-scale
paddings and a `calc(20px + ...)`. All seven fixed in
`prototype/draft-review.html` — none by loosening a rule.

**One check beyond §6.6** runs in the same runner, labelled `extra` rather than
numbered: Appendix A must list exactly the tokens `tokens.css` defines (69 of
them). Appendix A is a hand-maintained restatement of a file, which is the same
shape of problem §11.13 solves for Appendix B by generating it. Names are
compared, not values, because Appendix A abbreviates (`11` for `11px`) — and a
checker strict enough to compare values would have to re-implement the
formatting, at which point the appendix should be generated instead. Names are
where a rename or an omission hides.

Current output: `PASS 2 of 5 rules enforced; 3 blocked on M6, each with a
tripwire; 1 extra check beyond §6.6`.

---

## Exit test 4 — Alembic forward-only, and the Appendix B diff job

§11.13 asks for one thing with two directions: the schema has exactly one
source of truth, and CI proves it.

**What was built.**

- `api/margin/models.py` — 34 tables, SQLAlchemy 2.1 declarative. Appendix B as
  code, including the parts a less careful transcription loses: `ltree`,
  `halfvec(384)` with its HNSW index, `tsvector`, partial indexes,
  `num_nonnulls` checks, and the composite foreign keys.
- `api/migrations/versions/0001_...py` — generated from the models, then
  patched for what autogenerate cannot see: the extensions, the 263 frozen
  sector paths, the `fk_company_sector` cycle break, and the
  `BEFORE UPDATE OR DELETE` trigger that makes `audit_log` append-only.
  `downgrade()` **raises**. Forward-only is enforced by the code, not by
  convention.
- `margin/schema_summary.py` — reflects the database after
  `alembic upgrade head` and renders Appendix B, then splices it into
  BLUEPRINT.md's fenced blocks without touching the prose around them.

**Both directions are checked, and only together do they mean anything:**

| Direction | Catches | Command |
| --- | --- | --- |
| Appendix B diff | a migration applied without the document following | `schema_summary --check` |
| `alembic check` | a model edited without a migration | `alembic check` |
| `MANIFEST.sha256` | a migration edited after it shipped | `tools/freeze_migrations.py` |

A lock file (`api/schema/appendix_b.lock.json`) carries the full reflected
schema, so the check does not depend on Markdown rendering staying stable.

**Current state, all four green:**

```
77 passed                                                    (pytest)
No new upgrade operations detected.                           (alembic check)
ok  Appendix B and appendix_b.lock.json match
    `alembic upgrade head` (34 tables)                        (schema_summary)
ok  3 migration(s) unchanged since they were frozen           (freeze_migrations)
```

M0 built revision `0001`. Revisions `0002` and `0003` — M1's ingest and
resolution schema — landed in the tree while this report was being written, and
the line above was re-measured after they did. **That is the result worth
recording:** the gate held across a schema change nobody re-verified by hand.
The models still match head, Appendix B still matches what
`alembic upgrade head` produces, and all three migrations are frozen in
`MANIFEST.sha256`. A schema-of-record discipline that only holds while one
person is looking at it is not a discipline, and this is the first evidence
that this one does not need the looking.

Two schema decisions are worth naming, because both look like mistakes until
the reason is given:

- **`quota_ledger`** has a non-null `user_scope` surrogate inside its primary
  key, with `CHECK user_scope = coalesce(user_id, PLATFORM_SCOPE)`. Appendix B
  specifies `user_id` as nullable (platform-wide quotas have no user), and a
  nullable column in a primary key is not allowed. The surrogate keeps both:
  the nullable column the design calls for, and a key the database can enforce.
- **`audit_log.user_id` is deliberately not a foreign key.** §11.11 keeps audit
  rows after `DELETE /me` and pseudonymises them; a foreign key would delete
  the evidence that the deletion happened.

---

## What M0 leaves behind

| | |
| --- | --- |
| `api/` | the control plane, the schema of record, 77 tests |
| `ops/` | backup, manifest, restore drill, pruner, soak harness |
| `web/scripts/` | the design gate, the contrast measurement, the token parity check |
| `.github/workflows/` | `tick.yml`, `backup.yml`, `ci.yml` |
| `docs/adr/` | ADR-0001 (taxonomy), ADR-0002 (scheduling) |

Three secrets have to exist before any of this runs outside a laptop:
`DATABASE_URL`, `TICK_TOKEN`, `TICK_URL`. None has a default anywhere in the
code — `margin/config.py` refuses to start without the first two, and
`alembic.ini` deliberately has no `sqlalchemy.url` line. §0.4's rule is "no keys
in the repo, ever", and the way to keep it is to make the absence fatal rather
than convenient. `api/.env.example` documents the shape and holds no values.

## Carried into M1

1. **A 72-hour wall-clock soak against the deployed Space.** The only thing
   both soak runs cannot cover (§Exit test 1).
2. **A monthly drill against a real scratch Supabase project**, not a service
   container (§Exit test 2).
3. **§6.6 rules 2, 4 and 5**, which the gate will demand the moment `web/src`
   exists. No reminder is needed; the tripwires are the reminder.
4. **`/health` returns 503 on a system that has never ticked**, and that may be
   a bootstrap trap. §9.4 treats a stale control plane as high severity, and
   `seconds_since_last_tick` is `null` before the first tick — so a brand-new
   deployment reports `degraded`. Found by accident: the soak harness could not
   start against a freshly migrated database, because its readiness probe and
   the platform's would make the same mistake. If the Space's host gates
   traffic on `/health`, the first tick can never arrive, and the system cannot
   leave the state that is keeping it unhealthy.

   Nothing is changed here, because "never ticked" and "stopped ticking" being
   the same severity is a design decision in §9.4 and not a bug in the code
   that implements it. The two candidate answers — a distinct `starting` state,
   or a grace period keyed to the deployment time — differ in what an alert
   means, so they belong to whoever owns §9.4. The harness's own probe now
   accepts any HTTP response as "the process is listening", which is the right
   definition for it and settles nothing for the platform.

This list is in this report and not in BLUEPRINT.md's Appendix F, which is
where G25 went, for one reason: M1's migrations were landing in the tree while
this was being written, and appending to a shared document under concurrent
edits is how a finding gets lost in a conflict. Item 4 is the one that should
graduate to Appendix F once the tree is quiet.
