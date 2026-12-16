# 00 — Open gaps in the backend plan

Kept deliberately, as a live list. A plan that claims completeness is the least
trustworthy kind. Ordered by whether it would break the build.

## G1 — The worker has no scheduler (an actual flaw in doc 02)

[02](02-architecture.md) puts the worker on a free HF Space and [04](04-ingestion.md)
assumes scheduled ingests. **Free Spaces sleep when idle, and nothing wakes them.** A job
runner that sleeps is not a job runner, and the hourly RSS poll — which feeds the
receptivity signal that is the project's differentiator — silently never runs.

Options:

| Option | Cost | Trade-off |
| --- | --- | --- |
| **GitHub Actions cron** → authenticated `/tick` endpoint | free, 2,000 min/mo | 5-min minimum granularity; a public endpoint to protect. **Leaning this** |
| Supabase `pg_cron` + `pg_net` | free tier | scheduling lives in the DB, away from the worker code |
| Keep-alive pinger | free | fights the platform; wasteful and fragile |

Resolve before M0, because it changes the worker's entry point.

## G2 — NLI latency was optimistic

[06](06-email-engine.md) claims ~50 ms for DeBERTa-v3-base entailment. That is true on a
decent local CPU. On 2 *shared* vCPU (free Space) it is realistically 200–400 ms, so
~5 sentences × 2 candidate facts ≈ **1–4 s per draft** for gate 5 alone.

Still acceptable against a 15–25 s generation, but the number in that doc is wrong and
needs measuring. If it fails: distil to a smaller cross-encoder, or batch all sentences in
one forward pass (the obvious fix, and it should have been the plan already).

## G3 — The sector taxonomy is undefined

`domain_fit` and the `ltree sector_path` both depend on it, and it does not exist yet.
Needs: depth (3 levels), breadth (~12 roots), and a labelling policy for multi-sector
companies. Hand-building ~120 nodes for the Indian market is half a day and it is
load-bearing — a bad taxonomy silently caps `domain_fit` accuracy.

## G4 — Careers-page extraction has no design, and it is the most fragile component

Every site is different: Lever, Greenhouse, Ashby, Keka, a WordPress page, a Notion
embed. `need_fit` — one of seven features — rests on it.

The honest design is tiered: ATS detection first (Lever/Greenhouse/Ashby have stable JSON
endpoints and cover a lot of Indian startups), then LLM extraction from HTML, then
abstain. **Abstention is already the architecture** ([05](05-matching-ranking.md)), which
is what keeps this from being a crisis — but tier 1 needs building rather than assuming.

## G5 — Promised in the UI contract, absent from the schema

[06](06-email-engine.md) §UI contract promises the user can see *"facts considered and not
used"*. There is no table for rejected candidates and their rejection reason. Either add
`draft_evidence(draft_id, fact_id, selected, score, reject_reason)` or drop the promise.
Add it — it is the backing store for one of the better screens.

## G6 — Unspecified, mundane, and will cost a day each if deferred

- **Resume extraction schema** — the exact typed fields. Referenced everywhere, defined
  nowhere.
- **Skill normalisation pipeline** — ESCO is named, but the synonym-mapping and
  typing (language/framework/infra/domain) is undesigned.
- **API contract** — no endpoint list, and no SSE event schema for generation progress,
  which the design in [16](16-screens.md) leans on heavily.
- **Auth** — "session cookies" is not a design. Magic link is the likely answer.
  **Admin-surface auth is entirely missing**, and that surface can re-run extraction and
  decide merges.
- **Timezone policy** — `timestamptz` throughout is right, but IST send windows and
  date arithmetic over Indian sources need one explicit rule, written down once.

## G7 — Known-weak, accepted for now

- **Person ER across companies** is deliberately scoped down ([03](03-data-model.md)), so
  the same founder at two companies may appear twice. Accepted: over-merging people is the
  worse error. Should be *visible* in the UI rather than hidden.
- **Non-English company content.** Some Indian company sites are in Hindi or regional
  languages; extraction assumes English. Currently an unmeasured silent-quality hole.
  Minimum: detect language and abstain rather than extracting garbage.
- **No backup/restore.** Free-tier Postgres, no PITR. Ingests are reproducible from
  `raw_document` in R2, which is the real backup — but it is untested, and an untested
  restore is not a backup.

## What is solid

Stated so the list above is read as proportionate, not as collapse:

- the data model: temporal affiliations, fact ledger, field-level survivorship, versioned
  embeddings, reversible merges
- two-stage retrieval, and abstention rather than zero
- the double-send defences — outbox, DB-enforced idempotency key, no auto-retry on
  uncertain sends
- fact-binding + NLI entailment as one mechanism against both genericness and injection
- E8 gate calibration against real human emails
- the MCA stream-filter, and tokens-not-requests as the binding free-tier constraint

G1 is the only item that invalidates something already written. The rest are unfinished,
not wrong.

## Status after M6 (2026-12-07)

This document was written against the *plan*. Six milestones have since been
built, and the list is only worth keeping live if it says which items the code
settled. The gap bodies above are left as they were written — they are a dated
record of what was unknown then, and editing them would destroy the only thing
they are good for.

**Closed.**

- **G5** — `draft.evidence` carries the considered-and-not-used half, each
  rejected candidate with the `dropped_for` reason that rejected it
  (`generate/evidence.py`). It is a `jsonb` column on `draft` rather than the
  `draft_evidence` table this gap proposed, and migration 0008's note 2 argues
  the difference: §7.12's replay needs the inputs **frozen**, and a join
  recomputed at review time would read today's append-only ledger and report
  facts the generator was never handed. A forensics surface that lies is worse
  than no forensics surface.
- **G6 · résumé extraction schema** — the closed field vocabulary is defined in
  `profile/extract.py` and graded per kind by `eval/e5_profile.py`.
- **G6 · API contract** — Appendix C now lists every route M0–M6 built,
  including the five added as they were built.
- **G6 · auth** — magic link, as predicted, in M4; the admin surface the gap
  flagged is behind the same session and role check.
- **G6 · timezone policy** — one rule, in §11.6.
- **G6 · skill normalisation — closed by rejecting its own premise.** This gap
  names ESCO. `profile/skills.py` argues ESCO and O\*NET are *occupational*
  classifications — they have "database administrator", not "Postgres", and the
  whole of ranking axis 1 is that difference — and builds a hand alias table
  instead, passing an unknown token through casefolded rather than dropping it.
  The item is answered by a decision, not by the work it asked for.

**Still open, and now open with evidence rather than in prospect.**

- **G2 · NLI latency** is not merely unmeasured: §7.9's `DeBERTa-v3-base-MNLI`
  has **never run in this repository**. M6 ships G6 behind a provider protocol
  whose offline default measures lexical coverage, and a draft whose G6
  abstained says so in its gate report. The latency number in doc 06 therefore
  remains wrong-and-unmeasured, which is where this gap left it.
- **G6 · SSE event schema** — still absent. There is no `text/event-stream`
  anywhere in `api/margin/`, and [16](16-screens.md)'s progress UI leans on
  one. Appendix C closed the route-list half of this item and not this half.
- **G7 · non-English content** — untouched. The extractor still assumes
  English and still does not detect language, so it extracts rather than
  abstains. Unmeasured and silent, exactly as described.
- **G3**, **G4** and the rest of **G7** stand as written.

The last line above still holds, with one addition: **two items were closed by
deciding the gap asked for the wrong thing** (G5's table, G6's ESCO). A live
list has to allow that outcome, or it quietly becomes a backlog.

---

## Status after M7 and M8 (2026-12-08)

The same convention: the bodies above stay as written, and this section says
what the two milestones settled, what they contradicted, and what they
*added* — because a frontend and a send path raise gaps that a plan written
against the backend could not have had.

**Closed by M8.**

- **G6 · API contract** — Appendix C now carries the four routes M7 and M8
  added: `GET /list`, `GET /outbox`, `POST /outbox/{id}/adjudicate`,
  `POST /outbox/{id}/bounce`.
- **`handlers.UNIMPLEMENTED` is empty.** `send` was the last kind in it. The
  dictionary and its `/health` reporting stay, because the mechanism is what
  made the gap visible; there is simply nothing in it.

**Still open, unchanged.** G2's NLI latency, G6's SSE event schema, G7's
non-English content, G3 and G4. M7 did not touch any of them — and the SSE one
is now observable from the other side: S5 polls `GET /outbox` at a minute
because there is no event stream, which is the workaround that gap predicted.

### New, and each is a real limit of what shipped

**G8 — The frontend's API types are hand-written.** §6.1 says the client is
generated from the OpenAPI contract. It is not, and `src/lib/api/schema.ts`
argues why: every route returns `JSONResponse` with no `response_model`, so
FastAPI publishes no response schema and a generated client would type every
field `unknown`. Mitigated twice, and neither mitigation is the generated
client. The keys each screen reads are named once in
`web/src/lib/api/contract.json`; `expect()` asserts them at runtime and throws
naming the route — one legible error instead of a blank screen — and
`api/tests/test_m7_contract.py` drives all six of those routes against the
real application and asserts the live responses carry them, so a key renamed
in the backend fails the api suite rather than waiting for a reviewer to meet
a blank. What neither checks is the *type* of any value, or any nested field:
`tiers` being present says nothing about it being a mapping of counts.

*Closing it:* add `response_model=` to the eleven routes the frontend reads,
then run `openapi-typescript` in the same CI step as the gate. That is a
backend change with its own exit criteria, which is why M7 did not improvise
it.

**G9 — Fonts are loaded from `fonts.gstatic.com`, so two gate rules depend on
a third party.** §6.4 budgets fonts at 110 kB and `scripts/budgets.mjs` cannot
measure the bytes: the host serves a different subset per browser, so a figure
measured in CI would be CI's figure. Rule 5 is worse off — a screenshot taken
before the network delivered the families is a screenshot of the fallback
stack, and `document.fonts.ready` makes that a slow run rather than a flaky
one only while the host is up.

*Closing it:* self-host the three families as `woff2`, `latin` subset, in
`web/public/fonts/`. That makes the byte row measurable, removes the network
from rule 5, and is one commit. It was not done in M7 because subsetting and
licence review are real work and doing them badly would ship a worse set of
fonts than the host serves.

**G10 — The visual baselines are per platform.** `{platform}` is in
`snapshotPathTemplate`, so a developer's `-win32` images and CI's `-linux`
images coexist and neither defends the other.

*Narrowed, and the narrowing was forced.* As first written this entry said a
reviewer on Linux "gets no signal from the Windows baselines until CI records
its own", which was wrong about how Playwright behaves: a missing baseline is
not recorded quietly, it is **written and failed**. CI went red on the first
push for exactly that reason. So the Linux set now exists, recorded inside
`mcr.microsoft.com/playwright:v1.65.2-noble`, and the design-gate job runs
inside that same image with a step that fails if the image tag and
`@playwright/test` ever disagree. The recording environment and the diffing
environment are now one thing, which is what makes the Linux images worth
committing.

*What is still open:* two sets, not one. A third platform — a reviewer on
macOS — is in the same position Linux was in, and will meet the same red
build rather than a helpful message. The honest fix is to record only in the
container and have `npm run visual` on any host go through Docker, which
makes Docker a hard dependency of the gate for everyone. That is a trade
worth making deliberately and not in passing.

**G10b — Rule 5 defends a frame, not a reading.** `maxDiffPixels: 4` is
sized to the noise (1 pixel observed) and to the smallest real change
observed (17), so a changed word or a moved element fails. What it cannot
distinguish is *which* change: a diff says four hundred pixels moved, and
only a person looking at the image knows whether that is a fixed bug or a new
one. Every re-record in this repository has been read image by image, and the
two defects rule 5 has caught — the row overflow, and the review queue
drawing a telemetry statistic as a refusal — were both caught by reading,
once by reading a baseline and once by reading a re-recorded one. Nothing
enforces that habit.

*Closing it:* nothing mechanical closes it. The nearest useful thing is to
keep the diff artefact upload on failure, which CI does, so the image is one
click away from whoever has to judge it.

**G11 — Five of §6.4's eight budgets are unmeasured.** LCP, INP, CLS, 60 fps
at 220k rows and 16 ms from keypress to paint all need a browser under a 4×
CPU throttle. `scripts/budgets.mjs` prints each as `unmeasured` with its
reason rather than dropping it, and `tests/s2-virtual.test.tsx` holds the
property that makes the frame-rate row possible — tens of DOM nodes for
220,347 rows — which is a different claim and is labelled as one.

*Closing it:* a Lighthouse CI run or a Playwright trace with
`--cpu-throttling-rate=4` against the stories page, as a sixth check beside
the five. The numbers would then be real and the budget would start failing
builds, which is the point.

**G12 — Two interactions docs/16 specifies have no route behind them.**
`x` in S2 is "dismiss (which is a training label, not a hide)" and `e` in S4
edits a sentence. Neither is bound to a no-op: `x` is absent and `e` says
plainly that it is not in M7. Both need a backend verb first — a
`candidate_feedback` row for the label, a sentence-replacement route for the
edit — and the second has to decide what happens to the provenance of a
sentence a human wrote, which is a §11.14 question and not a UI one.

**G13 — Nobody outside this repository has used the review interface.** M7's
first exit clause, verbatim: "10 drafts reviewed end to end by a person who
did not build it". It is listed here because an unmet exit criterion that
lives only in a milestone report is an unmet criterion nobody re-reads.

**G14 — One-click unsubscribe is asserted, never observed.** M8's clause,
verbatim: "one-click unsubscribe works from a real client". The headers are
rendered, the token is derived and unique, `POST /u/{token}` is tested — and
whether Gmail draws its native control and posts to that URL is observable
only from a real mailbox, which §0.4 keeps out of this repository. Same
reason for listing it as G13.

## Status after M9 (2026-12-08)

Same convention: the bodies above stay as written. M9 is the reply loop, and
a loop that reads a mailbox raises gaps a plan written against outbound work
could not have had.

**Narrowed by M9, and not closed.**

- **G23 · reply classification accuracy** — the mechanism now exists and the
  number still does not. Every classified row stores `classifier`,
  `confidence` and `classified_at`; `POST /thread/{id}/classify` stores a
  person's correction as `classifier = 'human'`, so a corrected label does not
  carry the name of the model that got it wrong into the evaluation set it will
  become. After a few hundred real replies, G23's ~200 labels are a query.
  What reduces the exposure meanwhile is structural rather than statistical:
  `auto_reply` is reached from RFC 3834 headers **before any model runs**, and
  `classify.NOT_ENGAGEMENT` is a single constant, so §7.13's priors and
  §11.9's numerator cannot drift apart about what counts as a reply. No
  accuracy figure is claimed anywhere in M9.
- **G6 · API contract** — Appendix C now carries M9's five, and keeps the two
  it had already specified at the paths it specified them.

**Still open, unchanged.** G2, G3, G4, G7, G8–G14 (the frontend set), G15–G31
as listed. M9 touched none of them.

### New, and each is a real limit of what shipped

**The drill ran, and it found the defect that mattered.** `tools/m9.py drill`
delivered three messages against rows `outbox.mark_sent` had actually written,
and all three matched nothing: `mark_sent` stores the `Message-ID` **with** its
angle brackets, as the header went out, while an inbound `In-Reply-To` is
parsed without them, as RFC 5322 intends. Both sides correct, two spellings,
compared with `=` — **no real reply could ever have matched a real letter**, and
the branch it fell into is the privacy drop, which is designed to be silent.
The whole suite passed throughout, because the test fixture wrote the bare
form. `tools/m4.py connect-local` was added so the drill can run at all from a
clean checkout, and it refuses unless both transports are already incapable of
reaching a provider. The M9 exit report's §8.1 is the full account.

**G32 — No mailbox has ever been polled.** §0.4 forbids a credential in this
repository, so `users.history.list` has never been called against Gmail.
`REPLY_INBOX` defaults to `bag`, which reads `.eml` files from a directory;
`tests/test_m9_poll.py` drives the poll handler against an injected client and
covers the cursor, the first-poll-reads-nothing rule, `Expired` resetting the
cursor and admitting the gap, `Unavailable` backing off through `work.fail`,
the per-id match-and-drop, and the cursor advancing last. Every one of those is
a claim about **our** reaction to a provider's response. What is untested is
Gmail: that `historyId` behaves as documented, that an expired cursor arrives
as a 404 rather than something else, that `labelId=INBOX` filters what the docs
say, and that a real mailbox's volume fits `MAX_PER_POLL = 50`.

*Closing it:* one connected mailbox and one real reply. `tools/m9.py drill`
already reports `poll_exercised: false` with this reason, so the gap is in the
drill's own output and not only here. Listed for the reason G13 and G14 are:
an unmet exit clause that lives only in a milestone report is one nobody
re-reads.

**G33 — The referral chain writes a person row from a regular expression.**
This is the one M9 decision with real consequences, and the exit report argues
it at length. `evidence.WARRANT_RELEVANCE` lets a single `was_referred_by`
fact satisfy §7.9's Don't-Send gate alone, and that fact is asserted by code
that parsed a sentence. Four things bound it and none of them is the pattern
being good: `extract` refuses rather than guesses; `never_mention` still
outranks the warrant; `REFERRAL_AUTOSEND` is false so the chain ends in
`review`; and an address is taken from outside the referral sentence only when
a token of its local part matches the referred name.

*What is still open:* the extractor has never met a real referral. Two of M9's
five defects were failures of that refusal being **too strict** — a global
`re.IGNORECASE` that made `[A-Z]` match lowercase, and an address one sentence
away being dropped — which is the direction to fail in, and is also evidence
that the patterns were written against imagined mail. The honest measurement
is precision on real referrals, and it needs the same thing G32 does.

**G34 — `POST /thread/{id}/correct` is specified and not built.** §11.8's
in-thread correction sends an outbound *letter* after the system made a wrong
claim — with its own gates, its own audit trail and its own decision about
what happens to the provenance of a sentence written to retract another. It is
a sibling of `classify`, not a version of it. Appendix C lists it as `NOT
BUILT` rather than dropping it, and M9 did not improvise it for the reason M7
did not improvise G8's generated client.

**G35 — The referral graph is an asset with no picture of it.** §11.4: "the
graph is the asset; the list is not". `stats.graph` returns edges with both
endpoints named and `GET /replies/graph` serves them; nothing renders them, and
S5's thread view is specified and unbuilt. The data shipped ahead of the
screen deliberately — the claim that every referral edge raises the value of
the whole dataset is checkable only if the edges can be read — but a list of
edges is not the asset the sentence describes.

**G36 — A resurfaced thread does nothing.** `on_not_now` snoozes for 90 days
and the nightly `resurface` cadence returns the thread to `open` with a
`resurfaced` edge. Nothing composes the follow-up. §11.4's "check back in Q3"
currently means the user does the checking, and the system's contribution is
to put the thread back in front of them on the right day. Composing a
follow-up needs a draft bound to the *earlier conversation* rather than to
public facts, which is a §7.9 question — what warrants a second letter — and
not a scheduling one.

## Status of G4 (2026-12-15)

**Half closed, by the boards that already publish roles in a form a program can
read.** `margin.ingest.sources.openings` reads each company's YC job page and
any Ashby, Lever or Greenhouse board its own site links to, every six hours,
and lands each role as `has_open_role` with the skills its description names.
A role the board stops listing is retracted. Measured on the 131 seeded
companies: 29 list 191 roles on YC, and 2 more link an ATS board.

What this did not close, stated so the half is not read as the whole:

- **A careers page of the company's own** (27 of the 131) is not read. That
  is the LLM-extraction tier this gap describes, and it is still undesigned.
- **Keka, Darwinbox and Zoho Recruit** boards (6 of the 131 link one) have no
  public listing format this module reads.
- **A board is never found by guessing its name.** Guessing `apollo` on Ashby
  finds 28 roles at a different Apollo. A board counts only when the
  company's own page links to it, which costs recall and is the right trade.

## Status of G12 (2026-12-16)

**Half closed, and this list had not said so.** `e` in S4 edits a sentence:
`PATCH /draft/{id}/sentences/{ordinal}` (`generate/revise.py`, since
`d06bed5`). A citation survives only where the characters it covered are
still in the sentence, and the edited letter is re-gated against the same
stack as a generated one, which answers the provenance question G12 raised.
`x` in S2 is still absent: a dismissal that becomes a training label needs a
`candidate_feedback` verb, and none exists.

## Status of letter quality (2026-12-16)

**Letters are written by llama3.1:8b on the machine, about the real sender,
and G8 runs** (CHANGELOG, Unreleased — M11). What that did not close:

- **G8's floor was measured on the wrong genre.** 26.01 is the 5th percentile
  of *human YC prose* under `gpt2`. Real cold letters by people are not in any
  corpus this project holds. On model letters it refused nothing (minimum
  42.1) and it catches 17% of template letters, so the floor is safe and
  probably loose. A corpus of letters people actually sent would settle it.
- **The sender check reads specifics, not verbs.** Names, numbers and skills
  must be on the résumé; "I led" against a résumé that says "I built" passes,
  and so does a common-noun invention ("for a bank"). The person reading the
  draft is the check for those, and that is stated rather than assumed.
- **The People list still names the first-listed roles.** A letter now
  pitches a role that fits the résumé (`rank.role_fits`), but `receptivity`'s
  one reason for all open roles ("X has 9 open roles…, among them A and B")
  names the first two in the source's order, which can be roles far from
  the résumé.
- **Letters lean on one project.** All 16 letters in the 18-founder run
  named ARGUS-PRISM, the résumé's first project. The résumé lists projects
  and skills apart, so nothing says which project suits which role, and a
  letter may not say which skills a project used (G1 refuses it).
  Per-project skills need each project's bullets extracted, and the document
  is not kept, so that needs a re-upload.
- **No name, no sign-off.** The extractor's `_name` reads only the header
  before the first section, 8 characters on the dev résumé, so it found
  nothing; no user has a display name. Letters end with the ask, and the
  program adds the sign-off once there is one: Settings → Signature, or a
  display name. The résumé screens do not say that a name is missing.
- **One opening from two sources is two facts.** Cardboard's role came from
  two sources, and both facts were chosen for one letter. The letter names
  one role, so only the brief is padded.
- **Area words read as tools.** "backend" and "Full-Stack" are skills on the
  résumé and tags on job posts, so a letter can say "I work in AWS, backend,
  Docker".
- **Voice is measured but rarely steers.** Conditioning needs 150 words of the
  person's own writing; no profile in the dev database has them.
- **The golden set (E3) already drifted before this work.** It passes at the
  M5–M6 commit and fails from `d06bed5` on, with selection and prose
  differences in five of eight cases. This work changes none of its output
  (byte-identical to HEAD). Re-baselining it is a decision, not a fix.
