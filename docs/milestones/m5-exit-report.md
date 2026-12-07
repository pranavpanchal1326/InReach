# M5 — Profile intake: exit report

> **M5 · Profile intake** — E1 field-level F1 ≥ 0.90 · a correction bumps
> `profile.version` and demonstrably stales the right scores · raw samples
> discarded after feature extraction
>
> — BLUEPRINT.md §10.2, quoted whole

**Verdict: all three criteria pass, and the first passes far less convincingly
than the other two.** The cascade is asserted against Postgres from both ends and
on a second user as a control. The F1 is **1.000 on eight résumés written by
the extractor's author**, which is a number about the set as much as about the
extractor, and this report says so before it says anything else.

39 tests across four files, plus `eval/e5_profile.py` and `tools/m5.py`.

Three things up front.

1. **The F1 is self-labelled, and it saturated.** The first run of
   `eval/e5_profile.py` scored **micro 0.883, macro 0.807** and named five
   extractor defects. All five were fixed. The set now scores 1.000 and the
   harness prints `SATURATED` — it can no longer distinguish an extractor that
   got better from one that got narrower. §4 has the full account.
2. **The résumé does not survive intake, and the digest is how you can tell.**
   `resume_ref` is `sha256:…` of the submitted text, and it is the only thing
   in the row that the document could have produced. The fields carry quotes,
   bounded by the field they belong to, because §5.1's correction screen is
   not possible without them.
3. **Five extractor defects were found by the eval and five more decisions
   were found by writing the tests.** They are the part of this report worth
   reading.

| Found | Severity | Where |
| --- | --- | --- |
| `_GREETING` captured 24 characters past the match, so a profile would have instructed the generator to open every letter with a fragment of the person's Slack message | **a prompt built from a quoted private message** | §3 |
| The alias table had no analytics vocabulary at all, so a data engineer's résumé mined almost nothing | a whole category missing | §4 |
| Job titles were mined as skills — `backend`, and the employer's own name `razorpay` | a profile claiming the employer as a capability | §4 |
| `Role, Company` with the dates on the next line produced a wrong role, no employer, and no period | **the most common two-line layout, unparsed** | §4 |
| A bare `work` heading sectioned as part of the header, so every job was missed | a thin extraction with no visible cause | §4 |
| A project's name lost to its URL, and a project with no URL lost entirely | axis 2 cites "a piece of work", and got a link | §4 |
| A one-line paste (a PDF copied flat) produced a plausible thin extraction and no warning | silent, and invisible from the correction screen | §4 |
| `greeting_forms` was `{greetings: [], signoffs: []}` with no samples, not `None` | zero reported as a measurement | §3 |
| `give_address` wrote a `confirmed` row with no `evidence_url`, which the schema refuses | a fixture seeding a row production cannot produce | §6 |

---

## 1. What was built

| Module | Owns |
| --- | --- |
| `profile/extract.py` | §5.1's rule-based extraction, every field bound to a span |
| `profile/skills.py` | ADR-0001's hand-built alias table, and the pass-through for what it does not know |
| `profile/voice.py` | docs/06's ten features, the conditioning floor, and the prompt lines |
| `profile/store.py` | versions, corrections, and Appendix B note 1's cascade |
| `profile/routes.py` | `POST`/`GET`/`PATCH /profile`, `POST /profile/rescore` |
| `rank.py` | §7.7's three axes, abstention, and renormalised fusion |
| `handlers/scoring.py` | the `score` work kind, which §7.1's DAG did not have |
| `account/web.py` | `principal`, `unauthorised`, `needs_idempotency`, extracted from `account/routes.py` so two routers can share them |

Migration 0008 adds the three `draft` columns M6 needs, `gate_result.detail`,
and the `profile_correction` audit verb — without which every correction would
have ended in a 503 at the last statement, which is the shape of bug migration
0007 fixed for the ER route.

**`score` is a new work kind and §7.1's DAG does not list it.** The stage
between retrieval and generation was folded into "ranking" in the prose and had
no kind. It needs one for the reason every other stage has one: scoring a
user's candidate set is minutes of work over 150,000 companies, the tick is
bounded (§7.2), and the alternative is a request holding a connection open
while it ranks. It is in `USER_SCOPED` — unlike `embed` and `enrich`, which M2
and M3 deliberately moved out — because `candidate_score` is in Appendix B's
per-user half.

## 2. The exit criterion that passes convincingly

> a correction bumps `profile.version` and demonstrably stales the right scores

The word doing the work is **demonstrably**. A cascade that reports what it did
is testing its own arithmetic, so every assertion reads the state back out of
Postgres afterwards.

"The right scores" is three claims, and they are three tests:

- **a score from an older version is gone, not marked.** With a second user as
  the control: a cascade written with `WHERE profile_version <> :v` and no user
  predicate passes every other test in the file and empties the whole table.
- **an unsent draft moves to `held`, not `rejected`.** The gates have not
  re-run; nothing refused it. `held` means a human has to look again, which is
  what happened.
- **`approved` and `sent` are not touched at all.** A sent letter is a fact
  about what was said to someone, and `approved` is one click from being one.
  `rejected` is left alone too — a refusal is not re-opened by a correction.

**The cascade runs in the caller's transaction, not as a work item.** §7.11's
queue is "late, never wrong", and lateness is the wrong property here: a
`candidate_score` row that outlives its profile for one tick is a row another
request can read and rank on. `test_the_cascade_lands_in_the_callers_transaction`
rolls the correction back and asserts the staleness rolls back with it.

`python -m tools.m5 exit-test <email>` runs the same check against a live
database and reads every draft's state before and after. Two of its criteria
are vacuous on a deployment with no drafts, and the command says `vacuous` when
they are — the M0 report records what happens when an exit test does not.

## 3. Voice: what is measured, and what is allowed to steer

docs/06 lists ten features. The engineering is in the two places the module
refuses to answer.

**A feature the samples cannot support is `None`, not a default.** "This person
does not use contractions" and "nothing contractible was written" are different
facts and only the first should reach a prompt. This was wrong for
`greeting_forms`, which returned a pair of empty lists with no samples at all —
an empty list is a finding ("they open with no greeting"); no samples is not.

**Below `MIN_TOKENS_FOR_CONDITIONING` nothing conditions generation**, however
confident the numbers look. One sample gives a contraction rate of exactly 1.0,
and a letter written on it sounds like that one message rather than like the
person. 150 tokens is a round number chosen for the trade between "a rate means
something" and "the ask in S1 stays reasonable", and it is labelled as such
where it is read rather than presented as fitted.

**The greeting bug is the one worth recording.** The pattern captured the match
plus the rest of the clause, so the stored form was
`'hey — quick one, can you ta'`. `conditioning_lines` renders that form into the
prompt as the literal to open with, so a profile would have instructed the
generator to begin every letter with a fragment of the person's own message to
a colleague. The field is a *form*, and the test now asserts a length bound on
it as well as its value.

**The coefficient of variation is measured and gates nothing.** It is the same
statistic as the removed G3, which §8.10 found anti-correlated with its purpose
(AUC 0.393). That finding is about CV as a classifier *between writers*; it says
nothing against CV describing one writer's rhythm, which is all this asks of
it. The way those two uses stay un-confused is that the number never reaches a
threshold, and there is a test that says so.

## 4. The F1, and why the number is weaker than it looks

> Field-level F1 ≥ 0.90 on a labelled set of résumés

`eval/e5_profile.py` over `eval/e5_resumes.json`: eight synthetic résumés, each
naming the one difficulty it was written to carry, scored per field kind.

**The criterion as written says "E1 field-level F1 ≥ 0.90" and the harness is
called E5.** Both are correct in their own document, which is the problem:
docs/09's table numbers E1 as résumé → facts, §8.2's numbers it as the unbuilt
120-query retrieval set. §8.2 is operative — every eval built so far follows
it — so the harness took a free number there, and §10.2's wording was left as
written rather than edited to agree with work finished after it. The full note
is in §8.2. Nothing about the measurement changes; only what to call it.

**The bias is stated in the harness's own header: the labeller and the
extractor's author are the same person.** E0's argument for itself was that
"the labels are objective, so the person who wants a particular answer cannot
produce it by labelling". E5 does not have that property. What it has instead:

1. **The labels are what a reader would say, not what the extractor emits.**
   Several were beyond the rules when written and were left in.
2. **The per-kind table is reported, not just the micro average**, which is
   dominated by skills by a factor of four. An extractor that nailed skills and
   found no employers would clear 0.90 on the micro figure alone.
3. **The strict reading is the headline.** A field marked `unsure` counts as
   predicted, because `unsure` still puts the claim in front of the person. The
   lenient figure is printed as a second line so the cost is visible.

**The first run: micro 0.883, macro 0.807. FAIL.** And it named five defects:

| Defect | What it did |
| --- | --- |
| A bare `work` heading was not in `_SECTIONS` | r03 sectioned as one undivided header; every employer and role missed while the contacts came out fine |
| No analytics vocabulary in `SKILL_ALIASES` | r02 has no skills section, so everything is mined from bullets; `sql`, `dbt`, `redshift`, `snowflake` all missed in one document |
| `Role, Company` with dates on the next line | r07 produced `"Platform Engineer, Chargebee"` as a single `unsure` role and no employer — two wrong fields and a missing one from an unremarkable layout |
| Skills mined out of job titles | `Backend Engineer \| Razorpay` yielded the skills `backend` and `razorpay`; a profile claiming the employer's name would match every payments company in the corpus on `capability_fit`'s numerator while naming nothing the person can do |
| A project's URL taken as the artefact | r05 lost both project names, and the one with no repository was lost entirely |

All five are fixed, each as the general case rather than as the instance:

- `work` joins the heading table beside `work history`.
- The **analytics category** was added — `sql`, `dbt`, `redshift`, `snowflake`,
  `bigquery`, `databricks`, `clickhouse`, `duckdb`, `etl`, warehouse and BI
  tools — not the four tokens E5 asked for. The table had the ML vocabulary and
  the backend vocabulary and nothing between them. That distinction is the
  difference between fixing the table and fitting the eval.
- `_experience` now pairs a title line with a following line that is **nothing
  but** a date range. The `fullmatch`-shaped test is deliberate: a line that
  only contains a date is a bullet and is left alone.
- `_mined_skills` takes the spans of the role, employer and institution fields
  already found and will not mine inside them. The same token in a bullet still
  counts — "wrote the backend for the ledger" is a claim about work,
  `Backend Engineer` is a job.
- `_projects` reads the entry's name. In an experience bullet a repository URL
  is still the artefact, because there is nothing else to take.

**The set now scores 1.000, and that is a problem the harness reports.** It
prints `SATURATED`: every document was fixed *by changing the extractor*, so
the set has done its job and stopped discriminating. The number is evidence of
regression safety and of coverage of these eight shapes. It is not evidence
about résumés in general, and §7 lists what would make it so.

**One defect was found by writing the eval rather than by running it.** A
one-line paste — a PDF copied out of a viewer that drops the newlines — tripped
neither the two-column branch (that looks for many *short* lines) nor the
`len(fields) < 4` branch, because the contact details extract fine from one
long line. The result was a plausible-looking thin extraction with the entire
job history missing and no warning, which is invisible from the correction
screen and visible only from the jobs that are not there.

## 5. Ranking: the difference between zero and silence

§7.7's three axes are easy to compute and easy to get wrong in one way: by
scoring an unanswerable question as 0.0.

Every axis returns `None` for "could not look", and `fuse` renormalises over
the axes that scored. Two axes at 0.9 with the third silent blends to **0.9,
not 0.6** — the second number would rank a pair we know two good things about
below a pair we know three mediocre things about, purely for having failed to
measure something.

**Three deliberate asymmetries, each tested:**

- `capability_fit` is the share of *their* stated need, not of our skills. A
  sender who knows forty things and matches two of a company's three is a good
  fit; a denominator of forty ranks generalists last.
- `warrant` abstains on an empty profile and scores **0.0** on no overlap. The
  second is the common case and the reason the Don't-Send gate exists.
- `receptivity` decays from `valid_from`, never `asserted_at` — the difference
  between "they raised last week" and "we noticed last week", which for an RSS
  item is weeks.

**Four of §7.7's six receptivity events have no predicate in this corpus** —
engineering leadership change, product launch, changelog activity spike,
conference talk — and they are absent from the table rather than scored as
zero. The abstention carries their names, so the axis reports that two thirds
of itself is unimplemented rather than unfired.

**The weights are equal thirds and the product says so.** §7.7 needs 200 sent
letters to fit them; `sent_letters_for_fitting` is the counter and `/health`
surfaces it. There is nowhere in that module a fitted weight could come from.

**One deliberate omission.** A `capability_fit` overlap that comes from
`company.tech_csv` produces **no reason**, because that column is denormalised
and carries no `fact_id`. A reason without a fact is a sentence M6 could not
cite, and §7.8 binds every claim — so the axis scores and declines to hand the
composer anything.

## 6. §10.2's criteria

| Criterion | Result |
| --- | --- |
| Field-level F1 ≥ 0.90 | **pass, under a stated bias** — micro 1.000, macro 1.000 over eight self-authored résumés; first run 0.883 and five defects fixed; the set is now saturated |
| A correction bumps `profile.version` | **pass** — a correction is a new row, and both versions survive so the stale scores are identifiable |
| …and demonstrably stales the right scores | **pass** — read back from Postgres, with a second user as the control, and `approved`/`sent`/`rejected` asserted untouched |
| Raw samples discarded after feature extraction | **pass** — `measure_voice` takes text and returns numbers; `profile.voice` has nowhere to put a sample, `POST /profile` answers `discarded: true` beside a `sha256:` ref, and `tests/test_m5_profile.py` asserts the stored row holds no substring of the submitted text beyond the spans the fields are bound to |

The criterion names "E1" and the harness is called E5; §8.2 records why, and
nothing about the measurement turns on it.

## 7. Open after M5

- **The labelled set is eight documents this project wrote, and it is
  saturated.** What would fix it: résumés from people who have never seen the
  code, or a public corpus with third-party labels. Until then the F1 is a
  regression test wearing a benchmark's clothes, and `eval/e5_profile.py` says
  that in its own output.
- **Nobody has disagreed with the extractor.** S1 is the screen that would
  tell us where it is wrong; it is not built. `unsure` is the extractor's own
  estimate of where it expects to be corrected, which is not the same thing.
- **PDF and DOCX are not read.** `POST /profile` takes text. The decision is
  argued in `profile/routes.py`: a file would make the API own PDF extraction,
  and the text is what S1 shows for correction anyway. Somebody still has to
  paste it.
- **Voice is measured from samples that are pasted, once.** There is no path
  from a person's sent mail to their voice features, which is where the signal
  actually lives. M8 holds the mailbox.
- **`receptivity` is missing two thirds of §7.7's events**, and closing that
  depends on ADR-0004's demand-driven careers-page and changelog extraction,
  which sits *behind* ranking in the DAG. The dependency runs the wrong way and
  will need a decision, not just code.
- **The ranking weights are unfitted and will stay unfitted** until 200 letters
  have been sent, which needs M8 and real users. Everything downstream — tiers,
  the order of the queue, which companies a user ever sees — is currently
  equal-weight by default rather than by measurement.
- **`profile.preferences` is stored and read by nothing.** §5.1 lists it;
  no code path consumes it yet.
