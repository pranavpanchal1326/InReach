# M10 — Operate: exit report

> **M10 · Operate** — 14 days unattended with no manual intervention · the
> six-number dashboard and four alerts · retention job running · DPDP erasure
> with tombstones · the four legal documents published
>
> — BLUEPRINT.md §10.2, quoted whole

**Verdict: four of §10.2's five clauses pass against a real database; the
fifth — "14 days unattended" — is run compressed and is therefore a complete
test of the control plane's logic and an incomplete test of its endurance, and
the soak's own report says which it was rather than letting the number stand.**
The drill's report is `eval/results/m10_20261208T151241Z.json` and the soak's
is `eval/results/m10_soak_20261208T150631Z.json`.

| §10.2's clause | Result |
| --- | --- |
| 14 days unattended with no manual intervention | **Passes compressed, and the clause is qualified.** 1,008 ticks — exactly 14 days at §7.2's `*/20` cadence — with no manual intervention, no failed item and nothing stuck, plus §9.3's dashboard sampled and §9.4's four conditions evaluated **from outside the tick** throughout. What a compressed run cannot test is anything that only appears with elapsed time. §6 |
| the six-number dashboard | **Passes.** `NUMBERS` is a tuple of six, `snapshot` raises if it returns anything else, and a test fails when there are seven. §1 |
| and four alerts | **Passes, and one of the four cannot be observed from inside the tick.** That is a property of the condition, not a limitation of the code, and `observed_by` plus a CI step is how it is handled. §2 |
| retention job running | **Passes through the queue**, not by calling the handler: 12 rules, two of them new, enqueued and leased and completed twice to show idempotence. §3 |
| DPDP erasure with tombstones | **Passes, end to end, including the part that is irreversible.** A founder landed, erased, and then re-landed by the real ingest path — refused, and the address survives only as a hash on the permanent suppression list. §4 |
| the four legal documents published | **Passes as published, and no lawyer has read them.** All four exist, are served, and each is checked for the clause §11.10 says it exists to state. Every place that needs a legal identity carries an `[OPERATOR: …]` placeholder rather than an invented one. §5 |
| — | **UNRUN: the 14 days were not 14 days.** §6 says exactly what compression does and does not prove. |
| — | **UNRUN: nothing has been operated for real.** No mailbox is connected, no letter has been sent to a real address (§0.4), and so the dashboard's send outcomes and the reputation-block alert have never been driven by an MTA. §8 |

One migration, five modules under `api/margin/ops/`, one handler module, five
routes, four legal documents, `tools/m10.py`, a second soak profile, a CI step
that is the pager, and **86 tests across six files** — 22 on the alerts, 20 on
the legal surface, 18 on erasure, 9 each on the dashboard and the retention
rules, 8 on the schema mirror. The whole api suite is **1,324 tests and
passes**.

Three things up front.

1. **The entire application could not be imported, and no test had caught it
   yet.** `GET /legal/{slug}` was annotated `-> PlainTextResponse |
   JSONResponse`; FastAPI tries to build a Pydantic response field from a
   return annotation, a union of two `Response` classes is not one, and the
   failure is an `import`-time `FastAPIError` rather than a 500 on that one
   route. `margin.app` was dead — every route in the product, not just M10's.
   The first test that imported the app found it. §7.1.
2. **M10 found a pre-existing schema drift that the project's own drift check
   is structurally unable to see.** `margin/models.py` forbade
   `referral_recorded`, an `audit_log` verb migration 0010 permits and
   `replies.referral` writes. `schema_summary --check` compares Appendix B to
   the live database — *both sides come from the migrations*, so a declarative
   mirror that disagrees with the schema is invisible to it. §7.2.
3. **Appendix C's contract for `DELETE /person/{id}` cannot be implemented
   safely, and the route deviates from it deliberately.** The appendix lists it
   under "THE RECIPIENT (no account, no session, no confirmation screen)"
   beside `POST /u/{token}`. The unsubscribe route carries a 32-byte capability
   in its path; this one carries a `person_id`, which appears in `GET /list`,
   in a draft's provenance and in every forensics view. Literally
   unauthenticated, it is not a privacy feature — it is a corpus-deletion
   endpoint for anybody who can read a uuid out of a screenshot. §4.3.

| Found | Severity | Where |
| --- | --- | --- |
| `GET /legal/{slug}`'s union return annotation is an import-time `FastAPIError` | **the whole application could not be imported — every route in the product was dead, not just M10's** | §7.1 |
| `margin/models.py` forbade `referral_recorded`, which migration 0010 permits and `replies.referral` writes | **a drift the project's own drift check cannot see, in the file a reader opens to learn what a column may hold** | §7.2 |
| `dashboard.freshness` read ages and newest-fact timestamps in two independent `GROUP BY` queries and zipped them | a source reported under another source's age — silent, and wrong in exactly the direction that makes a stale source look fresh | §7.3 |
| `erase.capability_token()` was dead code that looked like the authorisation check | the one function a reader would check to see whether the erasure route is safe | §7.4 |
| `tools/m10.py` asserted `holds_role`, which is not in §7.2's closed vocabulary | the drill raised on its own fixture | §7.5 |
| the drill worked exactly once: its second run found its own tombstone, correctly refused the person, and reported `refused` | **a drill nobody can re-run is a drill nobody runs** | §7.6 |
| the drill's `tick_stale` perturbation was an `UPDATE` against a row that does not exist on a never-ticked deployment | break did nothing, fix did nothing, and the drill reported `opened: false, closed: false` beside `open_rows_while_firing: 1` | §7.7 |
| the drill erased a founder with no known address | §9.6's sharpest claim — the address cannot be re-derived — went unexercised while the clause read `pass: true` | §7.8 |
| the `dashboard_and_alerts` clause reported `pass: false` on a database nobody had drilled | a report that cannot be acted on: "never exercised here" is **unrun**, not failed | §7.9 |
| `_drill_letter` used `ON CONFLICT (email)` on `app_user` | `app_user`'s uniqueness on `email` is **partial** (`WHERE deleted_at IS NULL`, §11.11), so there is no index to name | §7.10 |
| `cmd_retain` called `.get()` on a `TickSummary` | `AttributeError` the first time the drill ran retention through the queue | §7.11 |
| `ops/soak.py` claimed the twenty-minute cadences were exercised over the whole 1,008-tick sequence | **the harness overstating its own coverage** — its first run returned `cadence_items_done: {"alert": 2}` | §7.13 |

---

## 1. Six numbers, and the count is the design

§9.3's own sentence is the specification:

> **One dashboard, six numbers.** Resisting the urge to build twenty panels.

`margin/ops/dashboard.py` makes that mechanical rather than aspirational.
`NUMBERS` is a tuple of six names in §9.3's own order, `snapshot` raises if
`tuple(body) != NUMBERS`, and `tests/test_m10_dashboard.py` asserts both. The
pressure on a dashboard is always to grow; every number here is individually
defensible; the only thing that holds the line in a year is a test that fails
when there are seven. §9.4's last line — "everything else is a dashboard
number, not a page" — means this is also where every *other* temptation lands,
so the ceiling matters more here than anywhere else in the system.

**Nothing in it is new data.** Four of the six are already computed for
`/health`. The two that are not are the two §9.3 describes as *trends* rather
than states, and a probe that must answer in milliseconds is the wrong place
for a seven-day window over `gate_result`:

- **freshness** is the p50 age of the newest fact per `source.kind` — grouped
  by what *arrived*, not by what last *fetched*. A source that returns a 304
  every hour for a month is green by `ingest_watermark` and stale by this, and
  §1's claim that "freshness is the product's whole value" is about the second
  one. Retracted facts are excluded: letting a retraction keep a source looking
  fresh would make the metric read best at the moment the corpus was least
  trustworthy. On an empty corpus it is `None`, not `0.0` — a p50 of zero reads
  as "the newest fact arrived this second", which is the opposite of what an
  empty `fact` table means.
- **the gate trend** is two windows and their difference, not a sparkline.
  `gate_result` carries no timestamp of its own (Appendix B keys it
  `(draft_id, gate)`), so the window comes from `draft.created_at`, which is
  the right clock anyway: the question is how the gates behaved on the drafts
  written this week. **Abstentions are reported and excluded from the rate** —
  §7.9's gates abstain when they have nothing to measure, and folding those
  into "did not reject" would make a gate that stopped running look like a
  gate that stopped rejecting.

**Number 5's third word is not an outbox state.** A *suppressed* send never
became an outbox row: `deliver.guard` refuses it inside the send's transaction
and writes `send_blocked` to `audit_log`. Counting only states would report the
two outcomes that produced a message and silently drop the one where the system
declined to produce one — and on this deployment that third one is the largest
of the three by design (§0.4).

**It holds no personal data, and the SQL is what guarantees that**, not a
promise: every query is an aggregate or a count, and the one identifier that
appears (`source.kind`) is ours. That property is what lets `tools/m10.py
dashboard` print it to a terminal and `.github/workflows/tick.yml` echo an
alert into a public job summary.

## 2. Four alerts, as episodes — and the one that cannot see itself

§9.4 is four rows and a reason:

> Only four conditions page, because an alert nobody acts on trains people to
> ignore alerts. … Everything else is a dashboard number, not a page.

`CONDITIONS` is a tuple of exactly four, keyed by the same four strings
migration 0011 wrote into `ck_alert_event_key`, and
`tests/test_m10_alerts.py` reads that CHECK **out of the live database** and
asserts the two agree. A fifth condition is then a schema change, which is the
friction §9.4's paragraph asks for.

**An episode, not a reading.** A condition true for a week is one thing that
happened, not 504 of them. `evaluate` opens an episode when a condition becomes
true and closes it when it becomes false; the second evaluation of a condition
that still holds refreshes `detail` — so an operator sees today's count rather
than the count at the moment it opened — and does not touch `opened_at`, which
is the only thing that makes "firing for three days" answerable. A **partial**
unique index on `alert_key WHERE state = 'firing'` is the guarantee: two
readers racing produce one episode and an `IntegrityError` rather than two
episodes and no error. `ON CONFLICT` cannot be used against it, because the
conflict target would have to name the predicate — so `evaluate` does
UPDATE-then-INSERT, and the test drives the index directly rather than trusting
the ordering.

Each condition reads the **fact** and not the consequence. `reputation_block`
reads `outbox.bounce_class`, not the audit row recording that the quota was
zeroed: an operator who restored the quota by hand has not made the block
untrue, and an alert that cleared when somebody changed a setting would invite
exactly that. It stays firing for 72 hours, because §9.8's runbook says "do not
resume for 72 h" and an alert that closed itself in twenty minutes would read
as resolved while the sender was still blocked. `uncertain_outbox` has **no
time window at all**: §7.10's `uncertain` is the one state nothing clears on its
own, and an alert that aged out would make the row invisible again — which is
the condition that made it a state rather than a retry.

### 2.1 The condition that cannot be observed from inside the tick

§9.4's third row is "no successful tick in 2 h". The evaluator runs *as a work
item inside a tick*, so by the time it runs, a tick has just succeeded. An
in-tick evaluator can never see this condition, and the honest options were to
drop the condition, to let it silently never fire, or to say so and put the
reader somewhere else. M10 does the third:

- `evaluate(session, *, observed_by)` records who looked. The in-tick handler
  passes `tick` and declares `BLIND_TO = ("tick_stale",)` **in its own
  result**, so a report built from the tick cannot imply it covered all four.
- `GET /ops/alerts` reads and writes nothing; `POST /ops/alerts/evaluate`
  records. That split is what lets an outside reader move the episodes without
  an operator refreshing a dashboard changing the alert history — and it is
  what lets the 14-day run sample continuously without manufacturing the
  history it exists to observe.
- `.github/workflows/tick.yml` posts to the recording route after every tick,
  with `if: always()`, so a tick that returned 5xx still gets its conditions
  evaluated. A `critical` condition **fails the job**; `high` and `medium` are
  annotations. And if the Space is gone entirely, the curl fails and GitHub
  mails the repository owner — the same fact by another route.

That is the pager a single-user product with no on-call can actually have, for
₹0. §9.4 owns *what pages*; GitHub Actions' own failure mail is the channel.

## 3. The retention job, running — through the queue

"Retention job running" is a claim about the control plane, not about a
function, so the drill enqueues it and leases it rather than calling it: a
handler that works when called by hand and never gets dispatched is precisely
the silent stop §9.11 is about. `schedule.CADENCES` carries `retain.nightly`,
and the drill's report records completed `retain` work items, each `done`, with
the rule set considered whole — `handle` raises if
`len(deleted) + len(skipped) != len(RULES)`.

M10 added two rules to the twelve, and each encodes a decision that reads like
an oversight if it is not written down.

**`alert_event_resolved`, 30 days, `state = 'resolved'` in the predicate.**
§9.7's "events and traces" window applied to the newest event table — and the
predicate is the whole of the decision. A *firing* episode is never deleted by
age: §9.4's reputation block is designed to stay open for 72 hours, and an
alert that aged out of its own existence while the condition still held is the
silent stop one table over. `tests/test_m10_retain.py` asserts a 400-day-old
firing episode survives the sweep.

**`person_tombstone`, permanent.** A tombstone with an expiry is an erasure
with an expiry: the row exists so the next ingestion run cannot recreate a
record somebody asked to have deleted, and the ingestion runs for as long as
the product does. It is also the cheapest row in the schema — one hash, one
date, one small object — so there is no storage argument on the other side
(§9.2). The rule carries its reason, which `test_permanent_rules_state_a_reason`
has required since M0.

## 4. Erasure, and the tombstone that makes it hold

> `DELETE /person/{id}` cascades to facts, drafts and embeddings, and writes a
> tombstone so re-ingestion cannot resurrect the record. **The tombstone detail
> matters.** Without it, erasure is undone by the next ingestion run, which
> would be a compliance failure that looks like a bug.
>
> — §9.6

The drill does exactly that, and then tries to undo it. From
`eval/results/m10_20261208T151241Z.json`:

```
preview   fact 1 · affiliation 1 · email_candidate 1 · entity_block 2
erased    fact 1 · affiliation 1 · email_candidate 1 · entity_block 2
          er_decision 0 · entity_merge 0 · person 1 · entity 1
          addresses_suppressed 1 · tombstones_written 1
after     person_rows 0 · fact_rows 0 · entity_rows 0
          address_rows_in_clear 0 · address_suppressed 1
re-ingest people_refused_by_tombstone 1 · person_came_back false
```

### 4.1 The cascade is written out, because three references do not cascade

`person_id` cascades from `person` on six tables and `subject_id` from `entity`
on three more, so "delete the person row" is *almost* the whole erasure. Three
references are `NO ACTION`, and a plain delete therefore **raises** — which
`tests/test_m10_erasure.py` asserts first, because otherwise "it worked" is not
evidence of anything:

| Reference | Why it blocks | What `erase` does |
| --- | --- | --- |
| `outbox.draft_id → draft` | the draft cascades from the person; the outbox row referencing it does not | deletes the outbox rows first |
| `outreach_event.person_id` | an event about a relationship with this person | deletes them |
| `draft_binding.fact_id → fact` | a sentence bound to a fact about this person | deletes those bindings |
| `er_decision.left_id/right_id` | §9.7 keeps `er_decision` **permanently** — "it is the training set" | deletes the rows naming this entity, and §4.2 argues it |
| `entity_merge.absorbed_id/surviving_id` | the reversible-merge record (migration 0003) | deletes the rows naming this entity |

Writing them out is also the only way the erasure can *count* what it removed,
and the counts are the only evidence left once the rows are gone. The final
delete is of **`entity`**, not `person`: the entity is what `fact.subject_id`
and `entity_block.entity_id` hang off, and deleting the person row would leave
both behind — the facts being precisely what §9.6 says must go. The company
survives, which a test asserts: a cascade that took it would delete facts about
everyone else who works there.

### 4.2 Three decisions that could have gone the other way

**The send record goes and the audit record stays.** §11.11 settles this shape
for the user's own deletion and the same argument holds for a recipient's:
`audit_log` survives because it is the evidence an erasure was honoured, and it
is not a second copy of what was erased. It needs no redaction — every subject
this system writes is one of *our* identifiers (`tombstone:<uuid>`,
`outbox:<uuid>`) or a hash prefix, never an address and never a name. The
`outbox` row does **not** survive, and that is the harder call: it holds
`recipient` in clear and the rendered letter in `payload`. Keeping it, even
redacted, would mean the one table that must not hold personal data after an
erasure is the one holding the most of it — and "redacted" is a promise about
every future column added to that table.

**Suppression is written, not deleted.** This looks like a contradiction —
erasing somebody by storing a hash of their address — and it is the right
reading of both duties. `address_sha256` is a hash: it cannot be written to,
sold, or read back, and it exists so `assert_sendable` refuses a letter this
product would otherwise be free to re-derive from a mail pattern tomorrow
(§11.1). §11.11 makes the same trade for a departing user's own suppressions
and for the same reason: *a person who said stop must not become contactable
again.* The suppression is written **before** anything is deleted, so a crash
loses the deletion rather than the suppression.

**`er_decision` loses rows, and §9.7 calls it permanent.** Both statements are
in the document and they conflict for exactly one kind of row: an ER pair
naming an erased person's entity. It is resolved in favour of erasure, because
one side is a statutory obligation to a person and the other is a training set
for a classifier that does not exist yet (§7.13: "nothing is trained; four
small components are fitted"). An erasure that spared a table because its
contents were useful would be an erasure in name. In practice the set is empty
— person-level ER is G7, open — and the code deletes and counts anyway,
because "this cannot happen" is how a cascade acquires a 500 three milestones
later.

### 4.3 Two authorities, and Appendix C is wrong

The route takes the **recipient's own letter** (`?token=`, the unsubscribe
token, which resolves to the person that letter was addressed to and is derived
under `MAILBOX_KEY` so it cannot be computed for anybody else) or **the
operator** on the tick token, honouring a request that arrived by mail at the
published address. Both are routes §11.10's fourth document promises; neither
is an account; §11.10's actual requirement — no account, no login, no
confirmation screen — is kept. A bare call is `401` and the response names the
two things that would work.

The capability must name *this* person: a valid token for somebody else's
letter is not authority over this record, and checking the subject rather than
only the signature is what makes that true. A test asserts it. The route never
says whether the person existed beyond what the caller already proved — for
anybody else the answer is a 401 — so it is not a lookup service for which
people the corpus holds, which is the property `consent.unsubscribe` keeps for
the same reason. Appendix C has been amended with the correction and the
argument.

### 4.4 Both doors into the `person` table are guarded

`corpus.land_many` is the ingest door. The guard is in the caller rather than
inside `_land_person` because that is the one place holding the pair the
tombstone is keyed on — a company and a name — before anything is inserted or
matched, and the refusal is **counted and returned**
(`people_refused_by_tombstone`) rather than swallowed: a silent skip would make
`people_created` drop with no explanation, which is indistinguishable from an
extractor that stopped finding people.

`replies.referral.chain` is the other, and it is the more pointed case. An
erasure says this person does not want to be in this corpus; a third party
naming them in an email is not consent they gave. §11.4's argument for the
referral warrant — "a colleague who knows both parties has stated in writing
that this contact should happen" — is an argument about *evidence*, not about
authority over somebody else's erasure. It refuses with a reason, which the
action table reports and a test asserts.

**What the tombstone cannot do.** The guard is exact on
`sha256(company_id ‖ 0x1f ‖ lower(name))`, because that is the identity
`_land_person` resolves on, and a guard that normalised differently from the
writer it guards is not a guard. A source that re-lands the same founder under
a different *spelling* creates a different identity and is not refused. Closing
that means fuzzy person matching inside a privacy guarantee, where a false
positive erases a different person's record — so the narrow guard that can be
stated exactly is the one that shipped, and it is recorded under **G7** in
Appendix F rather than in a docstring. The exposure is bounded: the suppression
row is keyed on the **address** hash, not the name, so a re-landed misspelling
is still unsendable.

## 5. The four documents, published

Appendix F **G24** read: *"The legal documents do not exist. §11.10 names four.
None is written. This blocks any real user, and nothing else blocks on it."*
All four now exist in `docs/legal/`, served at `GET /legal/{slug}` as the
Markdown they are committed as.

**One copy, in the docs tree** — not strings in Python, not rows in a table.
§11.13's rule about a second source of truth is the reason: a privacy notice
that exists twice will eventually disagree with itself about a retention
window, and the version history of these four files is the only change log a
free-tier product can honestly claim to keep. `privacy.md` §4 mirrors
`handlers/retain.py`'s actual windows; §6 lists the three things that survive
an erasure.

**The manifest is in code, and a missing file is an error.** `GET /legal`
answers `503` when a deployment is missing one, because "three of four
documents" is G24 again arrived at from the other direction, and a probe should
find it before a founder who followed a link does. Each entry carries a content
hash, so "what is deployed is not what was reviewed" is answerable without
keeping a copy of every version in the code.

**Each document carries one assertable claim.** §11.10's table says what each
document "must say", and `Document.required` is a phrase from that clause which
the file has to contain — checked for all four. That is a weak test of a legal
document and a strong test of the thing that actually goes wrong: a file
created to satisfy a checklist that says nothing about the clause it was
created for.

**Two things are not done, and the drill reports both rather than omitting
them.** No lawyer has read these (`reviewed_by_a_lawyer: false`). And every
place that needs a legal identity carries an `[OPERATOR: …]` placeholder —
registered name, address, grievance officer under DPDP §13, the statutory
window — rather than an invented one: a privacy notice naming a data fiduciary
that does not exist is worse than one that says the name is missing.

The fourth document is the one §11.10 calls "the one most products skip and the
one this product most needs", and it is the only one with a route behind it. It
tells a founder who never signed up how to be erased, and names both ways: the
token in the letter they still have, and a request to a human if they deleted
it.

## 6. 1,008 ticks, and what compression does not prove

§10.2's first clause is "14 days unattended with no manual intervention". At
§7.2's `*/20` cadence that is **1,008 ticks**, and `ops/soak.py --profile m10`
runs exactly that sequence: the same overlaps, the same forced lease expiries,
the same worker evictions as M0's 216-tick profile, with two additions that
are M10's own — on every sample it **GETs `/ops/dashboard`** and **POSTs
`/ops/alerts/evaluate`**, the second being the only reader that can see §9.4's
third condition.

`eval/results/m10_soak_20261208T150631Z.json`, **verdict PASS on all nineteen
checks** — M0's twelve and M10's seven:

```
1,008 ticks x 1 s   = 336 simulated hours at */20, 0.28 h wall clock
ticks posted              1154   non-200                 0
items enqueued            9024   processed distinct   9024
items failed                 0   leases recovered       90
worker restarts              8   evictions landed       8/8
leftover by state     done 9024  expired leases left     0
latency p50/p95/max   421 / 516 / 5764 ms
first→last decile     430.7 → 452.7 ms      database 13.6 MB

PASS  the_alert_cadence_ran
PASS  the_retention_job_ran
PASS  the_dashboard_answered_every_sample
PASS  the_dashboard_had_six_numbers_every_sample
PASS  the_four_conditions_were_evaluated_from_outside_the_tick
PASS  no_alert_needing_a_human_ever_fired
PASS  no_manual_intervention
```

Four things in that are worth reading twice.

**"No manual intervention" is defined, not asserted.** The run injected
**8 worker evictions and 90 forced lease expiries** — the harness killing the
worker mid-tick and ageing leases out from under it. That is *fault injection*,
and §10.2's clause is about whether a human had to make things better, so the
intervention count is the number of things the harness did to keep the system
running: zero. It posts, it reads, and it restarts a worker it killed on
purpose. The eight restarts are of that worker. The report lists the fault
injections beside the count so nobody has to take the distinction on trust.
`leases_recovered: 90` against `leases_left_behind_by_evictions: 90` is the
recovery doing the work a person would otherwise have done.

**23 samples, and the dashboard had six numbers in every one.** Not six keys
in the aggregate — six in each sample, named:
`freshness, gate_rejection, queue_depth, quota_remaining, send_outcomes,
uncertain_outbox`. §1's ceiling is asserted against a live HTTP surface 23
times over the sequence, not only against the function.

**The one episode in the whole run is the right one, and the outside reader
closed it.** `alert_event` ends with a single row:
`tick_stale, resolved, observed_by: tick`. It opened on the deployment's very
first tick — a database that has never ticked is the most stale a control
plane can be, which §2 is about — and the first ops sample, at tick 42, shows
`closed: ["tick_stale"]` from `observed_by: reader`. Nothing else ever fired:
`alerts_opened_during_the_run: []`, so
`no_alert_needing_a_human_ever_fired` is a statement about `uncertain_outbox`
and `reputation_block` never becoming true across 9,024 processed items.

**Latency did not drift**: 430.7 ms in the first decile against 452.7 ms in the
last, over 9,024 items and 13.6 MB of database. The single 5.76 s maximum is a
tick that was running when the harness killed the worker.



**What a compressed run cannot test** is anything that only appears with
elapsed time: a token expiring, a connection pooler idling out, a slow leak,
GitHub Actions dropping a cron window under platform load. It is a real test of
the control plane's logic and an incomplete test of its endurance, and the
report marks itself `compressed` rather than letting the tick count stand
unqualified.

**One consequence is specific, and the run corrected me about how large it
is.** `schedule.Cadence.bucket` reads the **real clock**, so what decides how
often a cadence fires is a run's wall-clock duration, not its tick count — and
that is true of *every* cadence, not only the nightly ones. An earlier draft of
this report and of `ops/soak.py`'s own comment claimed the twenty-minute
cadences were "exercised over the whole 1,008-tick sequence". The first real run
disproved it in one line: `cadence_items_done: {"alert": 2, "retain": 1,
"resurface": 1}`. 1,008 ticks at `--interval 1` is 26 minutes of wall clock,
which is two twenty-minute buckets and one nightly boundary. **The in-tick
alert cadence ran twice, not 1,008 times, and the soak now reports exactly
that** rather than a claim contradicted by its own field.

What carried §9.4's four conditions across the whole sequence is the **outside
reader** — 23 `POST /ops/alerts/evaluate` calls, `observed_by: 'reader'` — and
that is the same reader §9.4's third condition needs, for the same reason
`margin/ops/alerts.py` splits reading from recording (§2.1). The in-tick
cadence exists to make the evaluation happen when nobody is watching; this
harness *is* somebody watching. So the clause's evidence for the alerts is the
23 outside evaluations, and §3's evidence for the retention clause is the
queue, not the calendar. Fourteen nightly runs are observable only at
`--interval 1200`, which is fourteen actual days.

`INGEST_ENABLED` is false for both the soak and the drill, and both say so in
their own reports. Three of §7.4's sources are unrunnable without an operator
file — ADR-0003: `www.data.gov.in/robots.txt` is `Disallow: /`, so MCA and
DPIIT are snapshot-only and §0.4 commits no snapshot — and their cadences would
otherwise fail two work items per tick for a reason that has nothing to do with
M10. §13's rule is the one the test suite follows: fake the network, never the
database.

## 7. Twelve defects, and the first one made the product unimportable

### 7.1 `margin.app` could not be imported at all

`GET /legal/{slug}` returns Markdown or a problem document, so it was annotated
`-> PlainTextResponse | JSONResponse`. FastAPI builds a response model from the
return annotation; a union of two `Response` classes is not a valid Pydantic
field; and the error is raised **when the decorator runs**, not when the route
is called:

```
fastapi.exceptions.FastAPIError: Invalid args for response field!
  starlette.responses.PlainTextResponse | starlette.responses.JSONResponse
```

`margin/ops/routes.py` is imported by `margin/app.py`, so **every route in the
product was dead** — `/tick`, `/list`, `/outbox`, all of it. The fix is
`response_model=None` on the decorator, with the annotation kept: it says what
the function returns, and the argument says not to infer a schema from it.

The lesson is about what the module tests could not see. Nine M10 tests against
`dashboard` and `alerts` passed before this was found, because none of them
imported the app. The first test that did — `test_m10_erasure.py`, which needs
`TestClient` for the 401 — failed at collection. **A milestone that adds routes
has to have one test that imports the app, and it should be among the first
written, not the fourth.**

### 7.2 A schema drift the drift check cannot see

`margin/models.py`'s `AuditLog` CHECK omitted `referral_recorded`, which
migration 0010 added and `replies/referral.py` writes on every chained
referral. `python -m margin.schema_summary --check` compares Appendix B to
`alembic upgrade head`; both sides derive from the migrations, so a declarative
mirror that disagrees with the schema is outside what it compares.
`alembic check` did not catch it either, because it reports *missing
operations* and a CHECK's membership list is not one it diffs.

`models.py` is not decoration: it is what a reader opens to learn what a column
may hold, what `Base.metadata.create_all` would build, and what an ORM-level
insert validates against. A mirror that disagrees with the schema about which
actions are loggable is a document that will be believed.

`tests/test_m10_audit_vocabulary.py` now compares the two directly, and
generally: it reads each `CheckConstraint` off the declarative table and the
constraint of the same name out of `pg_constraint`, and asserts the sets of
quoted literals agree. It covers `ck_audit_log_action` and all five of M10's
own vocabularies, and asserts in the other direction too — a table in the
schema and not in `models.py` is the same defect reversed.

### 7.3 Two `GROUP BY` queries, zipped

`freshness` first read the per-source ages and the per-source newest-fact
timestamps in separate queries and paired them by position. `GROUP BY` makes no
promise about row order, so the failure mode was **a source reported under
another source's age** — silent, plausible-looking, and wrong in exactly the
direction that makes a stale source look fresh. Collapsed into one query; the
comment in the file records the near-miss, because the next person to add a
column to that return value is the person who would reintroduce it.

### 7.4 Dead code where the authorisation check should be

An early draft had `erase.capability_token()`, which looked like the function
that validates a recipient's capability and did not do it. It is the one
function a reader would check to answer "is this erasure route safe?". Replaced
by `person_for_token(session, token)`, which does the real
`outbox.unsubscribe_token → draft.person_id` lookup the route needs, and the
route compares the result to the path's `person_id` (§4.3).

### 7.5 A predicate outside the closed vocabulary

The drill fixture asserted `holds_role`, and `facts.assert_many` raised:
*"unknown predicate 'holds_role'; add it to margin.facts and to
survivorship_rule in a migration"*. §7.2's vocabulary is closed on purpose — a
predicate with no survivorship rule cannot be resolved later, and a typo'd one
is invisible to every query looking for the correct spelling. The fixture moved
to `declares_role`; a drill that needs a new predicate is a drill asking for a
migration.

### 7.6 The drill worked exactly once

Second run: land the founder, find the tombstone the *first* run wrote,
correctly refuse to create the person — and then report `refused: the drill's
own ingest produced no person row`. The guard working as designed broke the
harness that proves it works.

`_reset_drill_fixture` now undoes the previous run first, and the scoping is
the whole of its safety: it deletes `requested_via = 'drill'` tombstones and
nothing else. `VIA_DRILL` is in migration 0011's CHECK for exactly this reason
— a drill's synthetic erasure is distinguishable from a person's real one — so
it cannot reach a real tombstone even by accident. Everything else it removes is
addressed by the drill's own constants: one company name, one `.invalid`
domain, one model string, one source key, one address digest.

### 7.7 A perturbation that perturbed nothing

The `tick_stale` drill was `UPDATE ingest_watermark … WHERE source_key = :tick`
— zero rows on a deployment that has never ticked. So the break did nothing,
the fix did nothing, and the episode the *baseline* evaluation had already
opened (correctly: never having ticked is the most stale a control plane can
be) stayed open. The report read `opened: false, closed: false,
open_rows_while_firing: 1` — three numbers describing a drill that never ran,
beside a clause that was about to be marked pass.

Both halves fixed: the perturbation is an upsert, and `_healthy_control_plane`
establishes a just-ticked watermark before the baseline, so the drill starts
from a healthy deployment. The baseline is now empty and all four conditions
open and close:

```
baseline_firing  []
tick_stale       opened true · reopened false · open_rows 1 · closed true
source_failing   opened true · reopened false · open_rows 1 · closed true
uncertain_outbox opened true · reopened false · open_rows 1 · closed true
reputation_block opened true · reopened false · open_rows 1 · closed true
```

The two outbox conditions are exercised against a letter **the drill writes
itself** when the database has none — a user, a mailbox with no grant at all, a
profile, a person, a draft and one `queued` row to an `.invalid` address that is
never sent — rather than reporting half of §10.2's "four alerts" clause as
unrun for a fixture reason. An existing row is preferred and restored to the
state it was found in.

### 7.8 An erasure with nothing to suppress

The drill erased a founder with no `email_candidate` row, so
`addresses_suppressed` came back `0` while the clause read `pass: true`.
§9.6's sharpest claim — the address cannot be re-derived from a mail pattern
tomorrow — was the one thing the drill did not touch, and it is the only
irreversible write in the whole path. The drill now gives its own founder one
`.invalid` address, `status = 'guessed'`, `found_via = 'pattern'`, because that
is what the waterfall produces for a founder nobody has written to: the row this
erasure has to turn into a hash is the row the product would otherwise
re-derive.

### 7.9 "Never exercised here" is not "failed"

`tools/m10.py exit-test` required an `alert_event` row for each of the four
conditions, so the clause read `pass: false` against any database nobody had
drilled — including a healthy production one. That is a report nobody can act
on. It now separates the two questions: whether the *surface* is the one §9.3
and §9.4 describe (a property of the code), and whether *this database* has an
episode recorded for each of the four (a property of the database). An
unexercised condition is reported as **unrun**, with the command that would
exercise it and the test file that already does.

### 7.10 A conflict target with no index

`_drill_letter` upserted the drill's user with `ON CONFLICT (email)`. Postgres
refused: `app_user`'s uniqueness on `email` is **partial** —
`WHERE deleted_at IS NULL`, which is §11.11's revoked-not-deleted rule — so
there is no index for the conflict target to name. Replaced by a lookup and an
insert.

### 7.11 `.get()` on a dataclass

`cmd_retain` read the tick's result with `out.get("processed")`. `run_tick`
returns a `TickSummary` dataclass, so the first drill run through the real queue
raised `AttributeError`. It now reads `claimed`, `done`, `failed`, `retried` and
`duration_ms` as attributes — which are also the right five fields; `processed`
was never one of them.

### 7.12 One expected contract change, recorded rather than quietly absorbed

`test_api.py::test_tick_returns_a_work_summary` asserted that the first tick
schedules and completes **four** control-plane cadences. M10 appends
`alert.tick` at twenty minutes, so it is five. That is not a defect — it is the
test doing its job — and the comment now names all four cadences and the one
thing that is different about the new one: on an empty corpus the `alert` item
is the only one that *does* something, because it opens a `tick_stale` episode.
That is the condition firing correctly, not a failure.

### 7.13 The harness overstated its own coverage

`ops/soak.py`'s M10 block carried a comment saying the twenty-minute cadences
were "exercised over the whole 1,008-tick sequence", with only the nightly ones
qualified. Its own first run returned `cadence_items_done: {"alert": 2}` in the
same JSON object. Cadences read the real clock, so compression compresses all
of them, and a harness whose prose contradicts its own field is worse than one
that reports nothing — the prose is what gets quoted into a report, and it
nearly was. §6 now states it, the field names say `cadences_are_wall_clock…`
rather than `nightly_…`, and `cadence_items_done` is carried into
`tools/m10.py exit-test` verbatim rather than summarised, so the honest number
travels with the clause.

The general shape of this is worth naming, because it is the fourth time in
this milestone: §7.7, §7.8, §7.9 and this one are all the *harness* being
wrong while the system was right. A drill that cannot be re-run, a
perturbation that perturbs nothing, a clause that fails a healthy database, and
a comment that overstates the coverage — none of them is a defect in the
product, and every one of them would have been reported as evidence about the
product.

## 8. What is unrun, stated as unrun

1. **The 14 days were not 14 days.** §6. The sequence is exact and the clock is
   compressed; endurance is untested.
2. **Nothing has been operated for real.** No mailbox is connected and no
   letter has been sent to a real address (§0.4), so §9.3's send outcomes have
   never been driven by an MTA and the `reputation_block` condition has never
   seen a real `554 5.7.1`. Both are exercised against rows the tests and the
   drill write, which is a claim about the query and not about the wild.
3. **No alert has ever paged a human**, because there has been no human to page
   and nothing to page about. The CI step is wired and syntax-checked; no job
   has yet failed on a `critical` condition.
4. **No lawyer has read the four documents**, and the legal identity in all
   four is a placeholder. §5.
5. **The tombstone guard is exact on spelling.** §4.4, recorded under G7.
6. **`GET /ops/dashboard` has no screen.** S8 was never built; the renderer is
   `tools/m10.py dashboard`, a terminal view. The numbers are real and nothing
   displays them to anybody who is not at a shell.

## 9. What changed outside `margin/ops/`

| File | Change |
| --- | --- |
| `migrations/versions/0011_m10_operate.py` | `person_tombstone` and `alert_event`; the module constants drive the CHECKs so code and schema cannot drift on the four keys |
| `margin/models.py` | `referral_recorded` added to the audit CHECK (§7.2); `PersonTombstone` and `AlertEvent` mirroring 0011 |
| `margin/schema_summary.py` | `person_tombstone` into the shared-corpus group, `alert_event` into the platform group |
| `margin/corpus.py` | the ingest door's tombstone guard, and `people_refused_by_tombstone` in the returned counts |
| `margin/replies/referral.py` | the referral door's tombstone guard, as a refusal with a reason |
| `margin/handlers/retain.py` | two rules, and why one of them is permanent |
| `margin/handlers/ops.py` | the in-tick evaluator, declaring what it is blind to |
| `margin/work.py`, `margin/schedule.py` | `alert` at priority 2, `alert.tick` every 20 minutes |
| `margin/app.py` | the ops router, and `TICK_STALE_SECONDS` imported from `ops.alerts` so `/health` and §9.4 cannot disagree about the threshold |
| `margin/config.py` | `MARGIN_LEGAL_DIR`, for a deployment that is not a git checkout |
| `ops/soak.py` | `--profile m10`: 1,008 ticks, the dashboard sampled, the four conditions evaluated from outside |
| `.github/workflows/tick.yml` | the step that is the pager |
| `BLUEPRINT.md` | Appendix C's five new routes and the `DELETE /person/{id}` correction; Appendix F G24 resolved and G7 extended |
