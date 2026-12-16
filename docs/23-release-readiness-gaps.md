# 23 — Release readiness: the remaining gap list

**Reviewed:** working tree at `f5b254b` + 29 uncommitted files (all of M10)
**Date:** 8 December 2026
**Updated:** 9 December 2026 — M11 closed eight of these entries and part of
two more. See *What M11 closed* below; each entry's own section now opens with
its status, and the original text is kept underneath rather than rewritten,
because an audit that edits itself to match the fix stops being evidence.
**Updated:** 14 December 2026 — S3 is built, so P0.3 reads 7 of 9, and S5
now lists replies. The status lines and the screen table say so; the finding
under them is unchanged.
**Method:** full read of the module tree (36,673 lines of Python, the frontend
in full), both test suites **executed**, CI and ops workflows read, every
provider default traced, and the project's own registers (`docs/00`, `docs/22`,
BLUEPRINT Appendix F) checked against the code rather than taken on trust.
**Lens:** *if a paying stranger signed up tomorrow, what stops them?*

This audits the **built artefact**. `docs/00` lists plan-stage gaps, `docs/22`
is a closed audit of BLUEPRINT v3.0, and Appendix F tracks per-gap engineering
status; none of them covers executed tests, CI coverage, deployability or the
frontend/API seam.

---

## What M11 closed

Verified by execution, not by reading: the commands are in the sections below
and in `docs/24-deployment.md`.

| Entry | Was | Now |
|---|---|---|
| **P0.1** | No CORS anywhere | **Closed.** Configured for the credentialed case, `Vary: Origin`, an unlisted origin refused, and `cross_origin_ready` in `/health`. Verified against the running container. |
| **P0.2** | Nothing is deployable | **Closed.** `docker-compose.yml` + `.env.example`: db, migrations, api, web in one command, no value in the repository. Migrations to 0012, `/health` 200, `/tick` 200 with the token and 401 without, and all 98 `margin.*` modules importing inside the image. A dependency-declaration bug that made the image unbootable was root-caused and is now guarded by `tests/test_m11_packaging.py`. |
| **P0.3** | 3 of 9 screens | **Partly closed — 6 of 9 in M11, 7 of 9 since.** S0 Connect, S1 Intake and S8 Settings built in M11, each gated by axe, visual baselines in both themes, the 375px reachability check and the contract. S3, a founder's page, followed under the same gates. S6, S7 and S5's full form remain. |
| **P0.4** | Production config never run | **Partly closed.** The composed stack has been run and every claim above was checked against it. A real deployment on real infrastructure still has not happened, which is the rest of this entry. |
| **P1.2** | Lifetime contact cap unenforced | **Closed.** `tests/test_m11_lifetime_cap.py`. |
| **P1.3** | No rate limiting | **Closed.** `margin/perimeter.py`, with the budget counted before authority is examined on the routes where the order is the point. |
| **P1.4** | Operator surface shares the cron's secret; `admin` unused | **Closed.** `/ops/*` and `DELETE /person/{id}` take the token **or** an admin session, and `audit_log.actor` records which — so an erasure by a named colleague and one by the scheduler are no longer the same event in the log that exists to tell them apart. |
| **P1.5** | Appendix C and the code disagree on `DELETE /person/{id}` | **Closed.** The document was corrected, and corrected again when M11 added the third authority; the module's own header had gone stale the same way and now matches. |
| **P1.6** | State-changing GETs, no CSRF defence | **Closed, both halves.** §11.2's double submit server-side, and the client echo that pairs with it. The echo was missing while both suites were green — which would have been a `403` on every approve in a real browser. `web/tests/csrf.test.ts` covers the half Python cannot see. |
| **P1.7** | Desktop only | **Closed.** `.shell` carried `min-width: 1120px`, which did not make the layout work at 1120 — it scrolled the interface off the right-hand edge below it. Two breakpoints, and `web/visual/responsive.spec.ts` asserts at 375px that nothing overflows, the nav is in the viewport, and its links meet WCAG 2.2 SC 2.5.8. |
| **P2.6** | No Python lockfile | **Closed.** `requirements.lock.txt` pins every runtime dependency exactly; `--no-deps` in the image makes the lockfile the resolution. Four tests assert the pins and the declarations cannot drift apart. *Corrected at M11's close:* the lock install itself lacked `--no-deps` until the exit test found `opentelemetry-api` in the image unpinned; it now has it, with `pip check`, and a fifth test reads the Dockerfile. |
| **P2.4** | CI does not run the suites it has | **Partly closed.** A `gates` job runs ruff, mypy and the no-database tests in about a minute, and all three Python jobs install from the lockfiles. The regression suites this entry names are still not wired. |

Also fixed along the way, and not in the original list because reading could
not have found them — both were found by running tools over the tree for the
first time:

- **A real §7.7 scoring bug.** `warrant()`'s second signal fired on a
  `commits_to` fact without the sender and the recipient sharing any ground,
  so a draft could cite a shared commitment that was not shared and still
  clear §7.9's Don't-Send gate. Found by the first ruff run.
- **Two bug-hiding `except Exception` handlers** in the email-discovery path,
  where `safe_fetch` already converts every transport error.
- **An erasure's audit actor.** The authority reached the application log and
  not `audit_log`, so §9.5's column still could not name a person. Found by
  writing the test for the fix above and watching it fail on the wrong value.

Still open and unchanged: **P0.5** (nothing has been operated for real),
**P2.1** (the evaluation program's missing half), **P2.2**, **P2.3**,
**P2.5**, **P3**, and the remainder of P0.3 and P0.4.

---

## Verdict

**The backend is the strongest part of this project by a wide margin and is
close to done. The product is not close to done, and the distance is not in
the backend.**

Eleven milestones, 1,324 API tests, a real ledger, bitemporal facts, leased
work items, a schema CI diffs against the document that specifies it, and exit
reports that lead with what they could not establish. That is better
engineering discipline than most funded teams apply. Nothing below contradicts
that.

What stops a stranger is three structural facts, and none is a bug in the code
that exists:

1. **The two halves of the product have never been connected.** The SPA cannot
   call the API — no CORS, anywhere — and the frontend implements 3 of the 9
   specified screens and 6 of ~35 routes. There is no sign-in screen, no
   mailbox-connect screen and no résumé intake screen, so a user cannot reach
   the pipeline at all.
2. **It has never been deployed anywhere.** No Dockerfile, no Space config, no
   Procfile, no deploy manifest of any kind. Two scheduled workflows depend on
   infrastructure (`TICK_URL`, a hosted `DATABASE_URL`) that does not exist in
   this repository.
3. **Every AI claim runs on a stand-in by default**, and the full production
   configuration has never been run end to end. Drafts are templates,
   embeddings are hashes, entailment is token coverage, reranking is off,
   perplexity is off, reply classification is lexical, the transport is a
   recorder and the inbox is a directory.

**Where those three stand after M11** — stated here rather than by editing
the three above, because the finding and its fix are different facts and a
reader should be able to see both:

1. **Connected, and a new account can now get to work.** The two halves talk,
   in a composed stack that has been run and checked, and the path a new user
   actually walks exists end to end: sign in, connect a mailbox, paste a
   résumé, set a sending window, review a draft, watch it send. The screen
   count was 6 of 9 at M11 and is 7 of 9 now: S3, a founder's page with the
   source of every fact, has been built since. What remains are the screens
   that make the product *better* rather than usable — S6's forensics, S5's
   full reply graph and S7's field — so this fact is substantially retired
   rather than merely reduced.
2. **Deployable, and still not deployed.** There is a Dockerfile whose image
   boots, a compose file that stands the whole thing up, and a deployment
   document that says in its first line that the system *has not been
   deployed*. The two scheduled workflows still point at infrastructure that
   does not exist.
3. **Unchanged.** Every AI claim still runs on a stand-in by default and the
   full production configuration has still never been run end to end. M11 did
   not touch this and does not claim to. It is the largest remaining distance
   between this repository and the product it describes.

Severity: **P0** blocks the first real user · **P1** real correctness,
security or compliance consequence · **P2** quality claims unvalidated ·
**P3** hygiene.

---

## P0 — blocks the first real user

### P0.1 — The SPA cannot talk to the API. No CORS exists anywhere.

> **Closed in M11.** Configured for the credentialed case and verified against the running container; `docs/24-deployment.md` has the evidence. The text below is the original finding.

The client makes credentialed cross-origin calls:

- `web/src/lib/api/client.ts:36` — `BASE = VITE_API_BASE ?? 'http://localhost:8000'`
- `web/src/lib/api/client.ts:101` — `credentials: 'include'`

and `grep -ri cors api/` returns **nothing** — not a middleware, not a config
flag, not a line of documentation. A credentialed cross-origin request without
`Access-Control-Allow-Origin` and `Access-Control-Allow-Credentials` is blocked
by every browser, and `SameSite=lax` (`api/margin/account/routes.py:241`) would
withhold the session cookie even if it were not.

**Why nothing caught it:** the web suite mocks `fetch`, the API suite uses
FastAPI's in-process `TestClient`, and Playwright renders `vite preview` against
story fixtures. All three green, all three blind to the seam. No test anywhere
runs a browser against the real API.

**Fix:** `CORSMiddleware` with an explicit origin allowlist from config,
`allow_credentials=True`, plus one end-to-end test that boots both and signs in.

### P0.2 — Nothing is deployable

> **Closed in M11.** `docker-compose.yml`, `.env.example`, a Dockerfile whose image boots, and `tests/test_m11_deployment.py` to keep it that way. The text below is the original finding.

No `Dockerfile`, `Procfile`, `fly.toml`, `render.yaml`, Space config or
`requirements.txt` exists. Consequences already in the repo:

- `.github/workflows/tick.yml` fails without a `TICK_URL` secret, and the
  `/tick` worker it calls has no deployment target.
- `.github/workflows/backup.yml` dumps a `DATABASE_URL` that is localhost here.
- M10's "14 days unattended" was 1,008 ticks compressed to 1 s spacing against
  local Postgres. The exit report says so plainly; it is still not endurance.

### P0.3 — The frontend is 3 of 9 screens, and the missing ones are the entry

> **Partly closed in M11 — 6 of 9; 7 of 9 since.** S0 Connect, S1 Intake and S8 Settings were built in M11, and S3 after it; the table below is updated in place and marks what each added. S6, S7 and S5's full form remain, and the bullets after the table are struck through where they are answered.

| Spec | Screen | Built |
|---|---|---|
| §5.0 | **S0 Connect** — sign-in + mailbox OAuth | **built in M11** |
| §5.1 | **S1 Intake** — résumé → profile | **built in M11** |
| §5.2 | S2 The list | built, virtualised |
| §5.3 | **S3 Profile** — person/company with provenance | **built after M11**: a founder's page (the three axes, a timeline of their roles against yours, every fact with its source); no separate company page |
| §5.4 | S4 Draft review | built |
| §5.5 | S5 Track — threads, replies, bounces, referral graph | **outbox and a replies list** since M11; no thread view, no referral graph |
| §5.6 | **S6 Draft forensics (admin)** | **missing** |
| §5.7 | **S7 The field** (WebGL) | **missing** |
| §6.2 | **S8 Settings** — sending windows, timezone, caps | **built in M11** |

Routes in `web/src/router.tsx` were `/`, `/review`, `/draft/$id`, `/outbox`;
M11 added `/connect` and `/settings`. The client touched `/me`, `/list`,
`/queue`, `/queue/fill`, `/draft/{id}`, `/draft/{id}/approve`, `/outbox` — 6 of
~35 live routes — and now also `/auth/magic-link`, `/auth/logout`,
`/me/settings`, `/mailbox/connect/{provider}`, `/mailbox/{id}`, `/profile`
(GET, POST and PATCH) — 15 of ~35. Since M11, `/person/$personId` (S3) is a
route, and the client also calls `GET /person/{id}`, `GET /threads` and
`POST /outbox/{id}/withdraw`.

So the whole account layer (M4), the whole profile layer (M5) and the whole
reply loop (M9) are built, tested, and **unreachable by a user**. In particular:

- ~~No way to sign in → no session → every per-user route is unusable.~~
  **Answered in M11 by S0.**
- ~~No way to connect a mailbox → nothing can ever be sent.~~ **Answered in
  M11 by S0**, which also disconnects one.
- ~~No way to upload a résumé → `profile` is empty → ranking has no input,
  and ranking is the product's differentiator.~~ **Answered in M11 by S1**,
  which also shows every extracted claim beside the words it came from and
  takes a verdict on each — §5.1's "a profile a person corrected is worth more
  than one they were shown".
- ~~No settings surface → send windows, timezone and daily caps are
  unreachable, though the backend implements all three.~~ **Answered in M11 by
  S8.**

### P0.4 — The production configuration has never been run

> **Partly closed in M11.** The composed stack has been run and the claims in P0.1 and P0.2 were checked against it. A deployment on real infrastructure still has not happened.

Every quality-bearing provider defaults to a stand-in (`api/margin/config.py`):

| Setting | Default | The real thing |
|---|---|---|
| `COMPOSE_PROVIDER` (:165) | `template` | `groq` (llama-3.3-70b) |
| `EMBED_PROVIDER` (:109) | `hashing` | `bge` (BGE-small) |
| `RERANK_PROVIDER` (:134) | `none` | `cross-encoder` |
| `ENTAILMENT_PROVIDER` (:186) | `coverage` | NLI (gate G6) |
| `PERPLEXITY_PROVIDER` (:200) | `""` (off) | the strongest gate, AUC 0.955 |
| `REPLY_CLASSIFIER` (:303) | `lexical` | `groq` |
| `REPLY_INBOX` (:280) | `bag` (a directory) | Gmail `historyId` |
| `SEND_TRANSPORT` (:242) | `record` | `gmail` |

Each default is individually defensible and documented. Together they mean the
shipped default is a **simulation of the product**, and no run exists with all
eight switched to the real implementation. Cost, latency, quota consumption and
gate behaviour under the real generator are therefore unknown — see P2.3.

### P0.5 — Nothing has been operated for real

M10's own report: *"No mailbox is connected, no letter has been sent to a real
address (§0.4), and so the dashboard's send outcomes and the reputation-block
alert have never been driven by an MTA."* Correct and deliberate under §0.4.
It leaves unproven: the Gmail transport, OAuth refresh against live Google,
`historyId` polling, the bounce taxonomy, the reputation alert, and
`List-Unsubscribe` round-tripping from a real client.

---

## P1 — real consequence

### P1.1 — The test suite is flaky, and the exit report calls it green

> **Closed.** The flake was a real bug: `_read_state` rebuilt the MAC with a
> freshly minted expiry, so a `state` verified only within the second it was
> issued — and a person on Google's consent screen takes longer than that. It
> now verifies the payload it was signed over, and
> `test_a_state_still_verifies_after_the_clock_advances` moves the clock to
> prove it. The silent green is gone too: with no `DATABASE_URL`, a run that
> selects any database test stops before it starts, naming `-m no_db` as the
> way to run the rest (`tests/conftest.py`), and the fixture fails rather than
> skips if it is ever reached.

M10's report: *"The whole api suite is **1,324 tests and passes**."* Executed
here against real Postgres (`pgvector/pgvector:pg16`):

| Run | Result |
|---|---|
| full suite | **1 failed, 1323 passed**, 769 s — `test_m4_api.py::test_a_grant_with_no_refresh_token_is_refused_with_a_reason` |
| `test_m4_api.py` alone | **1 failed, 38 passed** — a *different* test, `test_the_callback_stores_the_grant_encrypted` |
| same file, ×3 | 39 passed, 39 passed, 39 passed |

Two failures in five runs, both in the **mailbox OAuth callback** — the
security-critical path that stores a live Gmail refresh token. It is
non-deterministic rather than merely order-dependent (three consecutive greens
on the configuration that had just failed), so the cause is shared state or a
clock, not test order alone. Root cause not pinned here; it needs pinning
before the number in the report can be trusted.

Compounding: a bare `pytest` with no `DATABASE_URL` reports **1,324 skipped in
7.6 s and exits 0** (`tests/conftest.py:51`). A developer or a CI step that
forgets the variable gets a green that tested nothing.

### P1.2 — §11.7's lifetime contact cap is unenforced

> **Closed in M11.** `api/tests/test_m11_lifetime_cap.py`.

`api/margin/retrieval/search.py:155`:

> `TODO(M8)`: §11.7's lifetime cap — two messages per recipient person, ever,
> across the platform, unless they reply — belongs in this fragment. It cannot
> be written yet: `outbox` has no rows until the send path exists.

M8 shipped. `outbox` has rows. The precondition is satisfied and the TODO is
still open. This is the **central anti-spam guarantee** of the abuse model
(§11.7) and the thing that makes "evidence-bound generation is structurally
expensive to abuse" more than an argument. Today suppression covers domains and
addresses; nothing counts lifetime touches per person.

### P1.3 — No rate limiting anywhere

> **Closed in M11.** `api/margin/perimeter.py`, and on the routes where it matters the budget is counted *before* authority is examined, so a guessing loop is stopped whether or not it ever presents a credential.

No middleware, no per-IP or per-user throttle, on any route. The exposed ones
that matter:

- `POST /auth/magic-link` — unauthenticated, sends mail. An email-bomb vector
  aimed at a third party, and a cost vector.
- `POST /u/{token}` — unsubscribe, unauthenticated by design.
- `DELETE /person/{person_id}` — erasure.
- `POST /queue/fill`, `POST /draft/{id}/regenerate` — each burns Groq quota.

### P1.4 — The operator surface shares the cron's secret, and `admin` is unused

> **Closed in M11.** `_authority` in `api/margin/ops/routes.py` takes the cron's token or an admin session and says which; `audit_log.actor` reads `admin:<user_id>` or `token:cron`. Proved by `test_m11_perimeter.py`, including on the erasure route, where an admin can erase and a signed-in non-admin cannot.

`api/margin/ops/routes.py:95` gates `/ops/dashboard`, `/ops/alerts` and the
erasure route on the **same `TICK_TOKEN`** the GitHub Actions scheduler sends.
Line 27 states the `admin` role on `app_user` exists and is deliberately not
used here. Consequences: one shared secret for a robot and every human
operator, no per-admin identity in `audit_log` for a dashboard read, and
rotating the cron token locks the operators out (and vice versa).

### P1.5 — Appendix C and the code disagree on `DELETE /person/{id}`

> **Closed in M11.** Appendix C was corrected, and corrected again when the admin session became a third authority. The module's own header had gone stale in the same direction — it still said the `admin` role was *not* used here — and now matches the code.

M10 §4.3 records the route deliberately refusing the contract's
unauthenticated, no-confirmation form, and it is right to: a `person_id` is
readable from `GET /list` and from any screenshot, so the contract's version is
a corpus-deletion endpoint for anybody. **Appendix C still specifies the unsafe
version.** The contract is what the frontend and `test_m7_contract.py` are
written against, so the authoritative document still describes a hole.

### P1.6 — State-changing GETs, and no CSRF defence beyond `SameSite=lax`

> **Closed in M11, both halves.** The server-side double-submit check, and the client echo in `web/src/lib/api/client.ts`. The echo is the part worth noting: without it both suites stayed green and every approve in a real browser would have been a `403`, because neither suite crosses the seam. `web/tests/csrf.test.ts` is what covers it now.

`GET /auth/callback` establishes a session and `GET /mailbox/callback/{provider}`
stores an OAuth grant. `SameSite=lax` deliberately permits top-level cross-site
GET, which is exactly how both are reached. The OAuth `state` MAC covers the
mailbox callback; the magic-link callback's protection is the token's own
entropy. No CSRF token exists for the authenticated `POST`/`PATCH`/`DELETE`
routes — `lax` is load-bearing for all of them, which is thin for a route set
that includes `DELETE /me`.

### P1.7 — Desktop only

> **Closed in M11.** Two breakpoints at the end of `web/src/app.css`, and `web/visual/responsive.spec.ts` — a mechanical gate rather than a second set of baselines, asserting at 375px that no screen scrolls horizontally, that the nav is inside the viewport and that its links meet WCAG 2.2 SC 2.5.8's 24px.

One `@media` rule in the entire frontend (`web/src/app.css`), none in either
token file. F10 ("no responsive/mobile spec") was logged in `docs/22` and is
still open. A review queue nobody can triage on a phone is a product decision
worth making on purpose, not by omission.

### P1.8 — M10 is uncommitted, so CI has never seen it

29 files: migration `0011_m10_operate.py`, the whole `api/margin/ops/` package,
`handlers/ops.py`, 86 tests, the four legal documents, `BLUEPRINT.md`,
`models.py`, `app.py`, `schema/appendix_b.lock.json`, `MANIFEST.sha256`. None of
it has been through `freeze_migrations.py`, `alembic check`, the Appendix B diff
or the design gate. The milestone's own report describes two drift bugs that
only a test run found; the gates that would catch the third have not run.

### P1.9 — An approval cannot be taken back

> **Closed.** Migration 0013 adds `withdrawn` to `ck_outbox_state`.
> `POST /outbox/{id}/withdraw` is one `UPDATE … WHERE state = 'queued'`, so it
> races the send handler's `FOR UPDATE SKIP LOCKED` claim and exactly one of
> them wins; a `leased` row answers 409. The draft returns to `review`, the
> withdrawal is an `outreach_event`, and `withdrawn` is not a contact state for
> P1.2's cap. Approving the same text again revives the row with a work item of
> its own. S4's approve toast offers `⌘Z` again, now wired to the route, and S5
> offers Withdraw on every queued row. `tests/test_withdraw.py`,
> `web/tests/shell.test.tsx`.

S4's approve toast used to read `⌘Z Undo`, and nothing bound `⌘Z`: the
prompt was drawn, the key did nothing. The prompt is gone — an undo the
product cannot perform is worse than none — and `⌘Z` now works where it can
(a marked line, which is local state). What it cannot do is withdraw an
approval: the approval and its outbox row commit together, `ck_outbox_state`
has no state for "withdrawn by the sender", and `POST /draft/{id}/hold` admits
only `review`, `gating` and `generating`. Closing it needs a forward-only
migration adding that state, a `POST /outbox/{id}/withdraw` that succeeds only
while the row is `queued` (never `leased`), and the toast's undo wired to it.
Until then the window between approving and the next tick is real and
unusable.

### P1.10 — Nobody outside development can sign in, because no sign-in link is delivered

`POST /auth/magic-link` issues a link and emails it to no one. M8's mail path
sends from the *user's* connected mailbox, and a person signing in has not
connected one yet; there is no system mailer, and §0.4 makes adding one a
decision rather than a convenience. In development `AUTH_LINK_IN_RESPONSE`
returns the link in the response, which on a reachable deployment would let
anybody sign in as anybody. So on a real deployment the only way in is an
operator running `tools/m4.py link` and handing the link over.

What is honest now: the response carries `delivery` (`none` or
`in_response`), S0 says "this deployment does not email sign-in links yet"
instead of "check your inbox", and the site's sign-in page no longer has a form
that claimed to send one — it is a door into the app, open only when the site
is built with `VITE_APP_URL`.

Closing it needs a decision only the operator can make: which service sends
system mail (a transactional provider, or SMTP), from which address, with SPF,
DKIM and DMARC for that domain. Then `delivery` gains `email`, the route sends
through it — after the two rate limits it already has, so it is still not a
mail bomb — and S0's copy follows the field it already reads.

---

## P2 — quality claims unvalidated

### P2.1 — The evaluation program is roughly half built, and the missing half is the product's core claim

| Suite | What it proves | State |
|---|---|---|
| E0 / E0b | retrieval + rerank, known-item | **built, run** |
| E2a / E2b | gate calibration, perplexity | **built, run** |
| E3 | 40 golden drafts, drift | **built, run** |
| E5 | résumé extraction F1 | **built, run, saturated** |
| **E1** | graded relevance on real queries | **missing — needs judges** |
| **E4 / E9** | **human rubric, blind, 3 judges — "does it read human"** | **missing** |
| E6 | evidence selection precision@5 | missing |
| E7 | NLI grounding, adversarial | missing |

Two consequences stated by the project itself and worth repeating:

- **M3's exit gate is UNRUN, not passed.** "Recall@20 ≥ 0.80 on E1" cannot be
  evaluated because E1 does not exist.
- **The central promise — the letter reads as though a person wrote it — has
  never been judged by a person.** G9 and G15 are open: no human study has run,
  and no genuine cold-email corpus exists to run it against.

### P2.2 — The gate stack is substantially unvalidated, and two gates were removed

From Appendix F and §8.10–8.11: G3 (burstiness) and G4 (specificity) were
**removed from gating** — their signal inverts with generator quality (AUC
0.393 and 0.319). G1's thresholds are unspecified while G3 defers to it (G16).
G6 (NLI) is untested and is now the load-bearing groundedness gate. G8 is the
strongest measured gate (AUC 0.955) but its catch rate fell 0.986 → 0.778 from
a 0.5B to a 1.5B model, and the production generator is ~47× larger (G19), so
0.778 is an optimistic ceiling. G2's false-positive rate on real
correspondence is unmeasured (G18) — "reaching out" is common in genuine
business email.

### P2.3 — Latency is a set of budgets with one measurement, which was missed by 13.7×

G13: the only budget ever checked was the cross-encoder — **p50 2,052.7 ms for
100 pairs against a 150 ms budget**. G2 (NLI entailment latency on 2 shared
vCPU, estimated 200–400 ms) has never been measured, and §7.9's draft budget
depends on it. No API route has a latency number.

### P2.4 — CI does not run the regression suites it has

`ci.yml` runs typecheck, the web tests, the five design rules, the schema diff
and `pytest`. It does **not** run `eval/e3_golden.py`, though E3 exists
precisely as an end-to-end drift regression, and `docs/09` lists E1/E2/E3/E7/E8
below threshold as CI-blocking. There is also no Python lint, no type check and
no coverage measurement: `api/pyproject.toml` has no `[tool.ruff]`,
`[tool.mypy]` or coverage config, and no such file exists elsewhere. 36,673
lines of Python are unlinted and un-type-checked.

### P2.5 — The measured corpus does not fit the chosen tier

G30, measured: 150,000 companies + 600,000 facts + 890,226 blocking keys =
**625.7 MB against a 500 MB free ceiling**, `fact` alone 344.6 MB — and that is
at four facts per company, where §10.2's target is a floor of three. G31 adds
that trigram blocking degenerates at that scale in ways the synthetic corpus
cannot separate from generator artefacts. M1's capacity target and the hosting
plan are incompatible, and no decision is recorded either way.

### P2.6 — No dependency lockfile for Python

> **Closed in M11.** `api/requirements.lock.txt`, with `pip install --no-deps` in the image so the lockfile *is* the resolution, and `tests/test_m11_packaging.py` asserting that the pins and the declarations cannot drift apart.

`api/pyproject.toml` pins ranges (`fastapi>=0.115`, …). No `requirements.txt`,
`uv.lock` or `poetry.lock`. CI resolves fresh on every run, so a transitive
release can turn CI red or — worse — green on different code than was reviewed.
`filterwarnings = ["error::DeprecationWarning"]` makes this sharper: the suite
already emits Starlette and FastAPI deprecations (`TestClient`'s httpx warning,
`HTTP_422_UNPROCESSABLE_ENTITY`), so the next minor bump can fail the suite on
nothing the project changed. The web side does have `package-lock.json`.

---

## P3 — hygiene

| # | Gap |
|---|---|
| P3.1 | `README.md:29` says "Nine milestones are closed". Eleven are (M0–M10), with reports. |
| P3.2 | The API suite is 12 m 49 s, serial. No `pytest-xdist`, no marker separating fast unit tests from DB tests, so the inner loop is the whole suite. |
| P3.3 | No `SECURITY.md`, `CONTRIBUTING.md`, `CHANGELOG.md`, `CODEOWNERS` or issue templates. |
| P3.4 | No error tracking or tracing (no Sentry/OTel/structured-log sink). `trace_id` is generated and never exported anywhere a human can search it. |
| P3.5 | **Narrowed 2026-12-16** (`api/tests/test_person_identity.py`). Within a company a person is now matched on `normalize.person_key` — accents, case, punctuation, spacing and leading titles folded, initials and "Sri" deliberately not — by one matcher both writers of `person` use, and the tombstone is keyed the same way (old `lower(name)` tombstones still refuse). §11.7's cap now also counts **per inbox**: the dev corpus had 14 guessed addresses shared by two co-founders with one surname, so one mailbox could have taken four letters. **Still open:** the same founder at two companies, or under an initial or transliteration, is two people — merging there without a strong identifier is the over-merge 03-data-model refuses — and non-English text (G7). |
| P3.6 | Two eval numbering schemes coexist (the E1→E5 rename), and `docs/03` is superseded but present. A new reader cannot tell which E1 a criterion means without reading `eval/results/README.md`. |
| P3.7 | Committed third-party content: a 2.9 MB `mapped workflow hero-demo.mp4`, a 198 KB saved competitor page and ~45 of its logo assets. `README` says these are "not in this repository"; they are. |
| P3.8 | No billing or plan model (F20, deliberately out of scope for the assignment — a real gap for a product). |
| P3.9 | The four legal documents are published and **no lawyer has read them**; every legal identity is an `[OPERATOR: …]` placeholder. |
| P3.10 | G21 (abuse model) is resolved as design and unmeasured: no adversarial run has tried to get 200 unbound letters out in an hour. G22: approve-without-edit rate, the headline product metric, has never been measured. |

---

## The shortest path to a product a stranger can use

Ordered by what unblocks the most:

1. **CORS + one real end-to-end test** (P0.1). Half a day. Until this lands,
   nothing in the frontend is verifiable against the real API.
2. **S0 Connect and S1 Intake** (P0.3). Sign-in, mailbox OAuth, résumé upload.
   This is what turns a tested backend into a usable product; M4 and M5 are
   already behind them.
3. **Deploy it** (P0.2). A Dockerfile, a Space or equivalent, real secrets, and
   let `tick.yml` hit something. Then P0.5's unknowns start resolving on their
   own.
4. **Commit M10 and let CI run** (P1.8). Cheap, and it is the gate that catches
   the drift class M10's own report found twice by hand.
5. **Pin the OAuth-callback flake** (P1.1), then re-assert the suite's green.
6. **Close the lifetime cap** (P1.2) and **add rate limits** (P1.3) before any
   real send. These are the two that have a victim if they are wrong.
7. **S8 Settings and the S5 reply surface** (P0.3). The backend is done; this is
   UI over existing routes.
8. **The human-judgement study** (P2.1). Three judges, forty drafts. It is the
   only thing that tests the claim the product is built on, and no amount of
   backend rigour substitutes for it.

Items 1–4 are days, not weeks, and none requires a design decision that has not
already been made somewhere in `BLUEPRINT.md`.
