# Changelog

Milestone by milestone, because that is how the work is specified
(`BLUEPRINT.md` §0.2) and each entry's real documentation is its exit report
in `docs/milestones/`. Those reports lead with what the measurement does
**not** cover; this file does not repeat that, so read the report before
relying on an entry here.

Dates are the dates the work landed. This project has not cut a release, so
there are no version numbers to give — the deployed version is `main`
(`docs/24-deployment.md` says what "deployable" currently means and what it
does not).

## 2026-12-16 — One human, two person rows (P3.5)

Narrows `docs/23` P3.5 without merging anybody. Tests:
`api/tests/test_person_identity.py`.

- **A respelling at the same company is the same person.** People were
  matched on `lower(name)`, so "Dr. Rahul Sharma." and "Rahul Sharma" at one
  company were two rows with two lifetime budgets. `normalize.person_key`
  folds accents, case, punctuation, spacing and leading titles — not initials,
  and not "Sri", which is usually a given name — and one matcher,
  `corpus.find_person_at_company`, now serves both writers of `person`.
  Across companies nothing changes: two "Vivek Kumar"s stay two people.
- **An erasure refuses the respelling too.** The tombstone is keyed on the
  same `person_key`. Tombstones already written with `lower(name)` cannot be
  re-keyed, so the check reads both; one erasure is still one row.
- **§11.7's cap counts per inbox as well as per person.** The dev corpus holds
  14 guessed addresses shared by co-founders with one surname (`choraria@…`).
  They are different people and stay separate, but the mailbox is one, so two
  unanswered letters to an address now stop a third whichever person it names.
  A reply from that address, or from the person being written to, lifts it.

## 2026-12-16 — M11, Perimeter & deploy

CORS for the credentialed case, rate limits, CSRF double submit, §11.7's
lifetime cap, a lockfile and an image that boots, and S0, S1 and S8.
[Report](docs/milestones/m11-exit-report.md). Nothing was deployed: the report
carries "a deployment on real infrastructure" as unrun.

- **An exit test that builds its own image.** `api/tools/m11.py` builds
  `api/Dockerfile` from the commit it runs on, boots it beside the compose
  database and checks each clause over HTTP. It signs in as an `.invalid`
  address and ends by deleting that account through `DELETE /me`, which is
  also the positive half of the CSRF check.
- **The image installs exactly the lock.** The exit test's first run found
  `opentelemetry-api` in the image and not in the lock: the Dockerfile
  installed the lock with resolution, so pip added what the lock left out at
  that day's newest version. Pinned, installed `--no-deps` and followed by
  `pip check`, so a gap now fails the build; a packaging test reads the
  Dockerfile to keep both flags.
- **The Docker test runs.** `test_m11_deployment.py`'s import check inside the
  image used to skip unless someone built `inreach-api:local` by hand; the exit
  test builds that tag and runs it.

- **A real PDF résumé, end to end, and what it broke.** Uploaded through S1
  on 2026-12-16 on the compose stack (llama3.1:8b, G8 on, nothing sent):
  sign-in, upload, profile, 120 founders scored, a letter drafted, rewritten
  and refused for approval. Seven defects found are fixed here, each with a
  test that fails without its fix.
  - *Right-hand dates go back under their rows* (`profile/document.py`).
    pdfminer boxes a right-aligned date apart from its row and orders it
    after the left column, so two schools read as two schools then two date
    ranges, four achievements then four `2026`s, and a project's `[GitHub]`
    landed under the next section's heading. A fragment is moved only when it
    is short, dated or a link label, right-aligned with another fragment
    (same right edge, different left edge — a sidebar shares its left edge),
    and shares a row with a line to its left. It goes **below** that line,
    never beside it: the degree pattern would have read the location into
    the degree. Words unchanged; E5 unchanged at F1 1.0.
  - *A title ending in a full stop keeps its employer and role*
    (`profile/extract.py`). `… Pvt. Ltd. | Python Development Intern.` over
    its dates failed the title test, and the dates were read as a position of
    their own. `from_profile` pairs the n-th role with the n-th employer, so
    a later job would have been mis-paired in the letter's brief.
  - *A link label is not a project.* `[GitHub]` was extracted as an artefact
    a letter could cite.
  - *Reasons name skills as the résumé writes them* (`GET /list`,
    `GET /person`). S2 showed "aws, backend, fullstack, google cloud,
    node.js and postgresql are on your résumé". Respelled for display with
    `Sender.respell`, which the letter's brief already used; `rank` still
    writes canonical names, so matching and `skills_in_reasons` are untouched.
    "LLMs is on your résumé" now agrees.
  - *A name set in capitals is signed in title case.* The letter ended
    "PRANAV". Only a name with no lower-case letter at all; "AJ" and
    "McKenzie" are left as written.
  - *Three or more skills joined by "and" are written as a list*, in an
    unbound sentence only: a binding's span is an offset into its sentence.
  - *A rewritten letter is replaced, not kept beside its rewrite.* "Rewrite
    letter" left the original in review, both could be approved, and two is
    §11.7's lifetime cap per founder. The queue hides the original once the
    rewrite is a usable letter (a refused rewrite hides nothing), and
    `approve` refuses it with 409 "Replaced by a newer draft".
  - Not changed, on purpose: the lowercase subject (docs/06's rule), and a
    degree on its own line reading `unsure` (S1 asks the person).

- **Letters are written by a local model, about the person sending them,
  and G8 runs.** Until now every letter came from the `template` composer,
  the sender was a name and nothing else, and G8 abstained on every draft
  because its scorer needed torch. Measured on 2026-12-16 with llama3.1:8b on
  18 founders in the dev database, nothing sent: G0 refused 2 for too little
  evidence, and each of the other 16 got a letter that passed every gate, 15
  of them on the first attempt.
  - *Citations are quoted, and the span is computed.* Asked for character
    offsets, the model wrote overlapping spans, `[0, 0]` and spans over the
    wrong words. It now quotes the words and `parse` locates them, falling
    back to the longest run the quote shares with its sentence, and `widen`
    extends a short quote over neighbouring words its own fact contains, so
    G7 no longer reads them as uncited. Ollama decodes against a JSON Schema
    whose fact refs are an enum, so a citation to a fact outside the brief
    cannot be written at all.
  - *The sender is held to their résumé* (`generate/sender.py`). The brief
    carries their roles, projects, skills and education from the profile's
    live fields (never phone or email), ordered by what the ranker said this
    recipient's roles ask for. A first-person sentence needs no fact binding
    when every name, number and skill in it is on the résumé, and G1 refuses
    one that is not, naming the words, so the retry knows what to drop. A
    sign-off in someone else's name ("Best, Alex", the recipient's own) is
    refused; with no name on file the letter ends with the ask.
  - *G8 runs, with the measured scorer* (`generate/gpt2.py`). GPT-2 small's
    forward pass in numpy (new dependency) instead of torch, reading the same
    checkpoint at the revision §8.11 used. Token ids identical to
    `transformers` on 63 texts and perplexity within 1.4e-5, so the 26.01
    floor stands. On real letters it refused none (minimum 42.1) and would
    have refused 17% of template letters. Weights in `.models/gpt2`, checked
    by digest.
  - *A broken answer is retried, not final.* An `Unusable` reply now gets the
    same targeted regeneration as a gate rejection, and its feedback is the
    parser's own sentence.
  - *A letter pitches a role the sender fits.* Every open role scored the
    same for selection, so the two chosen were picked by fact id, a hash:
    letters offered a backend engineer the UPSC Educator and Lead Product
    Designer roles. Selection now reads `rank.role_fits`, the per-role half
    of `capability_fit`: a role whose skills meet the résumé's ranks first,
    its reason names the shared skills, and the brief marks it
    `fits_sender`. Scores, G0 and what is sendable are unchanged. With no
    fitting role, the prompt says to write about what the company builds.
  - *The program signs the letter, not the model.* The prompt said "the
    sender has no name on file: end with the ask", and five of seven real
    letters ended with that sentence. The model now stops at the ask, and
    `sign` drops any closing it wrote ("Best,", "Thanks, Alex") and appends
    the sender's own signature or first name. A sentence that copies six or
    more words of the instructions is refused.
  - *A project is never tied to a skill.* The résumé lists projects and
    skills apart, so "ARGUS-PRISM, using LLM and natural language
    processing" joined two true fields into a claim neither makes. G1 now
    refuses a skill in the clause that names a project or employer, unless
    the name itself says it, as the ranker's "You built
    kafka-stream-replayer, which uses apache kafka" does. The prompt's own
    example taught "I built ledger-sync in Go and Postgres"; it now shows
    the two-clause form.
  - *Skills are written the way the résumé writes them.* The prompt showed
    canonical forms, and letters said "I work in aws, backend, fullstack,
    node.js". The brief and the facts' reasons now use the résumé's spelling
    (AWS, Node.js, PostgreSQL, RAG). A label a two-column PDF leaves on a
    skill ("Tools & Cloud: Docker") is dropped wherever skills are read, so
    stored résumés are repaired and the ranker sees Docker.
  - *Writing a letter no longer freezes the app.* `/tick` ran the composer
    on the event loop, so every screen hung while a letter was written (5–6
    s an attempt). It runs in a worker thread now, and the G8 scorer's first
    load is locked.
  - *A retried letter is one letter in the queue.* An attempt the gates
    refused waits in `gating` for its retry and is kept once the retry has
    written its own draft (§7.9's rejection set), so S4 listed every such
    attempt under "Being written" for good: three attempts at one founder
    read as two letters being written and one refusal. The queue and its
    counts now leave a superseded attempt out; the row is untouched.
  - *Fixed on the way:* G1 counted one `https://www.` address as two links,
    so every template letter citing a YC page was refused; G7 read the
    scaffold redaction leaves ("I saw you're .") as a claim; sector evidence
    cut mid-word ("…layer, compr") is offered to the model as whole words,
    trimmed only on a side the classifier's window really cut; the voice
    lines say "words", not "tokens", and gained hedging, lowercase and aside
    rules in both directions; the sender check refused a sentence that began
    with an ordinary word ("My main tools are…", "At Ledgerly I…",
    "Recently I built…") and the short forms "Postgres" and "Sklearn" of
    skills on the résumé; a citation whose quote is not in its sentence is
    dropped when the sentence keeps another, instead of costing the whole
    attempt; `widen` crosses "or" ("New Delhi or Gurugram").

- **Résumés upload as PDF or Word.** S1 used to accept pasted text or a
  `.txt` file and refuse PDFs. A new route, `POST /profile/document`, turns a
  PDF or `.docx` into text and stores nothing. The text appears in the box,
  and only what the person submits from there is read into a profile, so every
  extracted span still points at words they have seen.
  - *PDFs* go through `pdfminer.six` (new dependency, pinned). Its layout
    analysis reads a two-column résumé one column at a time, where the raw
    text layer interleaves them (the case `profile.extract` says no rule set
    can recover from). Link annotations are recovered under a `Links` heading.
  - *Word* is read with the standard library: body, tables, text boxes,
    content controls, headers and footers. Tracked deletions and field codes
    are skipped, and a hyperlink's address is shown when its words hide it.
  - *Refused, with the reason and what to do:* scans with no text layer,
    password-protected files, fonts with no character map, old `.doc`, `.odt`,
    `.rtf`, anything over 5 MB, zip bombs and XML with a `DOCTYPE`.
    Conversion is capped at 10 pages and 20 seconds, runs off the event loop,
    and is limited to 30 an hour per user.

- **Fit was zero for everyone, and now reads real openings.** Measured on the
  seeded stack: 234 of 234 scored rows had a fit of 0.000. YC's tags
  ("SaaS", "B2B") were filed as each company's technology, so a résumé's
  "python" never met anything. Three changes:
  - *YC tags are categories.* `yc-v2` files them as `operates_in` and leaves
    `tech_csv` empty; migration 0014 retracts the 125 facts `yc-v1` wrote.
  - *Openings, kept current.* A new source, `openings`, reads each company's
    YC job page and any Ashby, Lever or Greenhouse board its own site links
    to (never one found by guessing a name), every six hours. Each role
    lands as `has_open_role` with the skills its description names; a role
    the board stops listing is retracted. On 2026-12-15, 29 of the 131
    seeded companies listed 191 roles on YC. Compose schedules it through
    the new `INGEST_SOURCES`, with `INGEST_ENABLED` still off.
  - *Fit scores the best role*, not the union of every role a company lists,
    and its reason names the role ("They are hiring a DevOps Engineer, and
    docker and kubernetes are on your résumé").
  - *A company's open roles are one hiring signal.* Summed per listing, nine
    roles outscored a funding round, S2 printed nine near-identical reasons,
    and those reasons counted toward the two a row needs to be recommended.
    The freshest role now carries the weight and one sentence names the rest
    ("Landeed has 9 open roles on its Y Combinator job page, among them a
    Valuation Lead and a Property Advisor"); the directory's "hiring" flag
    adds nothing once roles are known. Fewer rows clear the bar, and the ones
    that do have two different reasons rather than one said nine times.
  - *"a Intern" is "an Intern".* Reasons choose the article by sound,
    acronyms included ("an SDE", "a UX Lead"), and a title that names a team
    is hired *for* ("hiring for IT & Compliance Operations").
  - *A role is matched in the résumé's line of work.* A developer was matched
    to a Sales Manager whose description mentioned LLMs. Titles are sorted
    into engineering, product, design, GTM and operations, and a role outside
    the families the résumé's own titles are in is not scored; a title that
    fits none is still scored. "Open Application" is not a role.
  - *A project warrants a letter by a skill it shares, said plainly.*
    Warrant matched letters inside a project's name ("ai" in "Companion")
    and wrote "You published ORBY…, which is about Product Manager - AI". It
    now matches whole skills, ignores ones too broad to mean anything ("ai",
    "backend"), and says which: "You built kafka-stream-replayer, which uses
    apache kafka, and their Backend Engineer role asks for it."

- **Seven defects found by driving the composed stack in a browser**, each
  invisible to the suites because none of them signs out, loses the network,
  or presses a key the interface advertises:
  - *The pipeline never moved under compose.* Nothing called `POST /tick`, so
    a fresh stack took a résumé and then never scored, drafted or sent, and
    `/health` sat at 503. A `ticker` service now stands in for `tick.yml`.
  - *Edits never reached the compose dev server* on a Windows or macOS host —
    a bind mount raises no file events in the container. `VITE_POLL` turns on
    polling there and nowhere else.
  - *Sign-out left you signed in, on screen.* A refetch that fails keeps its
    last data, so "Connected as …" stayed after the session ended, along with
    every cached answer for the next person on that tab. The cache is now
    reset.
  - *S4 offered `⌘Z Undo` after approving, and nothing bound `⌘Z`.* An undo is
    now a function the toast runs — by key or by click — and is offered only
    where one exists (a marked line). Approval has none; `docs/23` P1.9 says
    what closing that needs. `⌘Z` inside a text field stays the field's.
  - *S1 offered a signed-out visitor the whole résumé form*, which could only
    fail on submit. It now asks them to sign in first.
  - *Network and proxy failures surfaced as browser internals* ("Failed to
    fetch", a `SyntaxError` about `<`). They are now problem-shaped, and a
    `4xx` is no longer retried — which halves the requests a signed-out first
    paint makes.
  - *At 375px the list cut every reason to two words.* Rows stack on a phone
    and the reason wraps. The palette also reaches all six screens now, not
    three.
  `web/tests/resilience.test.tsx` pins the client half; the gate still passes
  all five rules with the desktop baselines unchanged.

- **The SPA↔API seam is runnable.** `docker-compose.yml` and `.env.example`
  bring up the database, the migrations, the API and the web client with one
  command, with every credential interpolated and no value in the repository.
  CORS is configured for the credentialed case and `/health` reports
  `cross_origin_ready`.
- **A dependency bug that made the image unbootable, fixed at the root.**
  `httpx` was declared as a development extra while `margin/ingest/fetch.py`
  imports it at module scope, so every container died on import.
  `api/tests/test_m11_packaging.py` now derives the package's real import
  closure by AST and fails if a runtime import is not a declared runtime
  dependency.
- **Lint and types, for the first time.** ruff over the whole repository with
  the rule set and its exclusions written down, and mypy clean on 99 modules.
  The first ruff run found a real §7.7 scoring bug: a `commits_to` warrant
  could fire without the sender and the recipient sharing any ground, and a
  draft built on it could clear the Don't-Send gate.
- **Two bug-hiding exception handlers removed** from the email-discovery
  path, where `safe_fetch` already converts every transport error.
- **CSRF, end to end.** §11.2's double-submit check on cookie-authenticated
  mutations, and the frontend echo that pairs with it — a half nobody had
  written, which would have been a `403` on every approve in a real browser
  while both test suites stayed green.
- **The operator surface takes a named person.** `/ops/*` and
  `DELETE /person/{id}` accept an admin session as well as the scheduler's
  bearer token, and `audit_log.actor` records which — so an erasure by a
  colleague and one by the cron are no longer the same event in the one log
  that exists to tell them apart.
- **The screens a new account cannot do without.** There was no sign-in
  screen, so the only way into a deployment was a terminal command; no
  résumé intake, so `profile` stayed empty and §7.7 ranked against nothing;
  and no settings, so the sending window and daily target were unreachable.
  S0, S1 and S8 now exist — 6 of the 9 specified screens — each gated by
  axe, visual baselines in both themes, and the contract.
- **The interface is reachable on a phone.** `.shell` carried
  `min-width: 1120px`, which scrolled the whole interface off the right-hand
  edge below that width rather than making it work there. Two breakpoints,
  and `web/visual/responsive.spec.ts` asserts at 375px that nothing
  overflows, that the nav is in the viewport and that its links meet WCAG 2.2
  SC 2.5.8.
- **Appendix C's erasure contract corrected**, and the module and the
  document now agree about how many authorities the route takes.
- Governance: `SECURITY.md`, `CONTRIBUTING.md`, `CODEOWNERS`, this file, and
  issue templates.

### Found by driving the running product in a browser

Four defects that 1,414 Python tests, 79 web tests and five green design-gate
rules could not see, because none of them is a browser signing in. Each is
fixed with the regression test that would have caught it.

- **Résumé intake failed for every user, always.** S1 derived its
  `Idempotency-Key` from the first 64 characters of the résumé, so that a
  double submit would be one intake. A résumé's first 64 characters contain a
  newline; a newline is not a legal header value. Chrome threw
  `TypeError: Failed to execute 'fetch' on 'Window': Invalid value` before the
  request left the browser, and onboarding could not be completed at all.
  jsdom's `fetch` does not enforce RFC 9110's grammar, which is why the suite
  was green. Keys are now hashed into a header-safe, bounded, still-stable
  value inside `call()` — one place, so no screen can reintroduce it — and
  `web/tests/idempotency-key.test.ts` asserts the grammar directly.
  `PATCH /profile` and `PATCH /me/settings` built their keys out of
  `JSON.stringify` and were one non-Latin-1 character from the same failure.
- **The sign-in link was a dead end.** `GET /auth/callback` set the session
  cookie and answered `200 application/json`: the person was signed in and
  looking at a JSON document on the API's origin, with nothing to click.
  `GET /mailbox/callback/{provider}` did the same immediately after a Google
  consent screen. Both now `303` a browser back into the client — a new
  account to the résumé screen, a returning one to the list — while every
  caller that reads a body still gets the identical JSON, decided by `Accept`.
  The destination is a literal from the route plus `WEB_BASE_URL` (defaulting
  to the first CORS origin), never anything the request carried;
  `api/tests/test_m12_return_to_client.py` tries four open-redirect payloads.
- **The product's first sentence to a new user was a problem document.**
  Signed out, the list read *"The list did not load — Sign in with a magic
  link (§11.2)."*; signed in with no profile, *"The list did not load — POST
  /profile with résumé text first (§5.1)."* The second is also untrue: the
  list loaded, and answered. Both are now the onboarding step they describe,
  with a link to it, in one `Refusal` component shared by the four screens
  that had each written their own — and a real fault still renders as a fault,
  with its trace id.
- **The documented Google redirect URI was a path no router serves.**
  `.env.example` said `<PUBLIC_BASE_URL>/account/mailbox/callback`;
  `account/routes.py` builds `/mailbox/callback/{provider}`. An operator
  following the file got `redirect_uri_mismatch` and could never connect a
  mailbox. Corrected — and `.env.example` now documents the settings it
  omitted, including the eight provider switches that decide whether this
  generates letters or fills in a template, and `GROQ_API_KEY`, which is read
  straight from the environment and appeared in no document at all.

## 2026-12-08 — M10, Operate

Fourteen days unattended (run compressed, and the report says so), §9.3's
six-number dashboard, §9.4's four alerts, the retention job, DPDP erasure
with tombstones, and the four published legal documents.
[Report](docs/milestones/m10-exit-report.md).

## 2026-12-08 — M9, Replies

A reply ingested, classified and chained into a new warranted draft; an
out-of-office correctly not counted as a reply.
[Report](docs/milestones/m9-exit-report.md).

## 2026-12-08 — M7 and M8, the review interface and the send path

S2 virtualised over a corpus-scale list, S4's draft forensics, the keymap
registry and the command palette; then twenty messages sent with no
duplicates and no uncertain outcomes, SPF/DKIM/DMARC, one-click unsubscribe
from a real client, and the bounce taxonomy.
[M7](docs/milestones/m7-exit-report.md) ·
[M8](docs/milestones/m8-exit-report.md).

Followed by rule 5 recorded on Linux, which caught a telemetry pill the
Windows baselines had not.

## 2026-12-08 — M5 and M6, the profile and the draft it warrants

Field-level F1 ≥ 0.90 on the résumé intake, a correction that bumps
`profile.version` and stales exactly the right scores, raw samples
discarded; then forty golden drafts with correct bindings and G1–G8
calibrated.
[M5](docs/milestones/m5-exit-report.md) ·
[M6](docs/milestones/m6-exit-report.md).

## 2026-12-07 — M4, the account layer

Sign-in with no password anywhere, mailbox connect and revoke verified at the
provider, per-user quota, and row-level security asserted against a second
user. [Report](docs/milestones/m4-exit-report.md).

## 2026-12-07 — M3, Retrieval

Hybrid fusion, cross-encoder rerank and MMR, at Recall@20 ≥ 0.80 on E1, plus
two generated columns. [Report](docs/milestones/m3-exit-report.md).

## 2026-12-07 — M2, the founder-email waterfall

A hundred real founders through the full waterfall, the six-status
distribution by mail provider, and one `confirmed` address traced back to the
artefact that proves it. [Report](docs/milestones/m2-exit-report.md).

## 2026-12-07 — M0 and M1, foundations and data

`/tick` advancing work unattended for 72 hours, a nightly backup restored
once, the CI design gate, Alembic forward-only with the Appendix B diff; then
150k companies with at least three facts each from DPIIT, YC, MCA and RSS
with watermarks, and entity resolution with a review queue.
[M0](docs/milestones/m0-exit-report.md) ·
[M1](docs/milestones/m1-exit-report.md).
