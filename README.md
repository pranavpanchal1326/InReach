<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/hero-dark.svg">
  <img alt="InReach. A cold email that can prove every sentence it writes. Beside the title, a five-line letter to a founder with two claims underlined and footnoted to the two facts they are bound to, and a strip of eight gate checks." src="docs/assets/readme/hero-light.svg" width="100%">
</picture>

<br>

[![CI](https://github.com/pranavpanchal1326/InReach/actions/workflows/ci.yml/badge.svg)](https://github.com/pranavpanchal1326/InReach/actions/workflows/ci.yml)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-0f766e.svg)](LICENSE)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776ab.svg?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688.svg?logo=fastapi&logoColor=white)
![PostgreSQL 16 + pgvector](https://img.shields.io/badge/PostgreSQL_16-pgvector-4169e1.svg?logo=postgresql&logoColor=white)
![React 19](https://img.shields.io/badge/React-19-149eca.svg?logo=react&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-strict-3178c6.svg?logo=typescript&logoColor=white)

**[Watch the film](https://youtu.be/6AQ8yC7zoJg)** ·
**[Quick start](#quick-start)** ·
**[How it works](#how-it-works)** ·
**[The screens](#the-screens)** ·
**[Status](#status--measured-and-what-the-measurement-misses)** ·
**[Blueprint](BLUEPRINT.md)** ·
**[Gap register](docs/23-release-readiness-gaps.md)** ·
**[Changelog](CHANGELOG.md)**

<br>

<a href="https://youtu.be/6AQ8yC7zoJg">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/film-dark.svg">
    <img alt="Watch the InReach launch film on YouTube: The sentence that proves itself, 81 seconds." src="docs/assets/readme/film-light.svg" width="100%">
  </picture>
</a>

<sub>▶ <b><a href="https://youtu.be/6AQ8yC7zoJg">Watch the 81-second launch film</a></b>: one cold email, from a wall of identical ones to a letter where every line has a source.</sub>

</div>

<br>

InReach writes cold email to Indian startup founders, where the ask is a job
and the person reading owes you nothing. A letter like that gets one test: the
founder replies *"how do you know that?"* InReach is built so that you can always
answer. Every claim in a draft is bound to a stored fact. Every fact carries the
source URL and the exact span it came from. If a sentence can't be bound, it
isn't written.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/numbers-dark.svg">
  <img alt="At a glance: 11 milestones closed, 1,458 backend tests, 117 client tests, 38 tables, 8 generation gates, 6 of 9 screens built, 4 public sources, and 0 emails ever sent." src="docs/assets/readme/numbers-light.svg" width="100%">
</picture>

---

## Contents

<table>
<tr>
<td valign="top" width="33%">

**The idea**
- [One sentence, taken apart](#one-sentence-taken-apart)
- [Why not rank on who you know](#why-not-rank-on-who-you-know)

**The system**
- [How it works](#how-it-works)
- [The gate stack](#the-gate-stack)
- [The screens](#the-screens)

</td>
<td valign="top" width="33%">

**Running it**
- [Quick start](#quick-start)
- [Development](#development)
- [What CI enforces](#what-ci-enforces)

**The truth about it**
- [Status, and what was not measured](#status--measured-and-what-the-measurement-misses)
- [Constraints enforced in code](#constraints-this-repository-enforces)

</td>
<td valign="top" width="33%">

**Finding your way**
- [Repository layout](#repository-layout)
- [Tech stack](#tech-stack)
- [Documentation map](#documentation-map)
- [A note on the name](#a-note-on-the-name) · [Licence](#licence)

</td>
</tr>
</table>

---

## One sentence, taken apart

Most generators write a sentence and hope it's true. InReach goes the other way:
a sentence can only exist if it can point at something. The diagram follows one
claim from the letter down to the ledger row it rests on, and on to the three
gates that read that row again before anything is sent.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/anatomy-dark.svg">
  <img alt="A draft sentence whose claim span is bound through draft_binding (span 19 to 64) to a fact row: a sha256 fact_id, subject, predicate, object, valid_from, source, evidence span and hash, and retracted_at, the only column ever set. Gates G5, G6 and G7 read the fact; with no binding, the sentence is not written." src="docs/assets/readme/anatomy-light.svg" width="100%">
</picture>

The ledger is **append-only**. `fact_id` is a content hash, so re-ingesting the
same fact lands on the same row. `retracted_at` is the only column that ever
changes. An entity merge is resolved when it is read, not by editing rows, so
undoing a wrong merge costs nothing.

---

## Why not rank on who you know

The reference tool for this problem, Mapped, ranks on *biographical
coincidence*. In its demo, the `Connection` column reads "Men's Lacrosse". That
works for investment-banking recruiting, where the ask is a coffee chat and the
currency is tribal affiliation. It doesn't carry over to Indian startups, where
the ask is a job and the founder has no alumni obligation to the sender.

So InReach ranks on **warrant** instead: a reason the message is worth the
founder's time, traceable to something the company actually did.
[§1 of PLAN.md](PLAN.md) makes the full case. This is not a clone.

| | Ranking on affiliation | Ranking on **warrant** |
|---|---|---|
| **The question** | *Who do we both know?* | *What did this company do that I can speak to?* |
| **The evidence** | A shared school or club | A fact with a source URL and the span it came from |
| **When it is wrong** | Invisibly: the letter still reads well | Visibly: the binding is missing, so the sentence is not written |
| **What a reader can check** | Nothing | Every underlined claim, one click from its source |

---

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/pipeline-dark.svg">
  <img alt="Six stages: Ingest writes company and fact; Resolve writes er_decision and email_candidate; Rank writes candidate_score; Generate writes draft and gate_result; Review, the one human stage, writes outbox; Send and reply writes message and thread. A dashed loop carries a referral from a reply back to ingest. Beneath them all, the work_item queue claimed by one scheduled POST /tick." src="docs/assets/readme/pipeline-light.svg" width="100%">
</picture>

Nothing on this path is worked out at send time. Each arrow is a row written to
a table, and that row outlives the process that wrote it. Only one stage involves
a person: **⑤ Review**. Every other stage runs unattended, and none of them can
send anything a person hasn't approved.

<details>
<summary><b>The full flowchart</b>: every source, model and decision on the path (click to expand)</summary>
<br>

```mermaid
flowchart TD
    subgraph ingest["① Ingest — four sources, politely"]
        A1[DPIIT registry]:::src
        A2[Y Combinator]:::src
        A3[MCA filings]:::src
        A4[Company RSS]:::src
        A1 & A2 & A3 & A4 --> B[["company<br/>normalised, watermarked"]]
        B --> C[["fact ledger — append-only<br/>sha256 id · predicate · object<br/>source_url · evidence span"]]
    end

    C --> D{{"entity resolution<br/>er_decision + review queue"}}
    D --> E[["founder email<br/>pattern → DNS → SMTP waterfall<br/>six statuses, never guessed"]]

    subgraph rank["② Rank — against you, not against a crowd"]
        R0["your résumé<br/>→ profile, versioned"]:::you
        R1["hybrid retrieval<br/>lexical + vector fusion"]
        R2["cross-encoder rerank"]
        R3["MMR — no two of a kind"]
        R0 --> R1 --> R2 --> R3
    end
    C --> R1
    R3 --> F["three tiers<br/>strong match · worth a look · thin evidence"]

    subgraph gen["③ Generate — bound, then gated"]
        G1["compose from the chosen facts only"]
        G2{{"G1–G8 — structure · blocklist<br/>burstiness · specificity · fact currency<br/>NLI entailment · swap test · perplexity"}}
        G1 --> G2
    end
    F --> G1
    G2 -->|"any gate rejects"| G3["regenerate, or hold<br/>never silently softened"]
    G3 --> G1

    G2 -->|"all pass"| H["draft, with its evidence<br/>and every check's number"]
    E --> H
    H --> I{{"④ A person reads it<br/>approve · hold · regenerate"}}
    I -->|"approved"| J["send window · per-mailbox warmup<br/>lifetime cap · unsubscribe header"]
    J --> K["outbox — exactly once,<br/>or recorded as uncertain"]
    K --> L["⑤ reply classified<br/>a referral chains into a new warranted draft"]
    L --> C

    classDef src fill:#1f2937,stroke:#475569,color:#e2e8f0
    classDef you fill:#312e81,stroke:#6366f1,color:#e0e7ff
```

</details>

### One rule holds it together

**Nothing calls the next stage directly** ([§7.1](BLUEPRINT.md)). Every stage
writes rows to `work_item`, and a worker claims them under
`FOR UPDATE SKIP LOCKED`. So a single scheduled `POST /tick` is the only entry
point. A tick returns inside its time budget whether the queue is empty or holds
a hundred thousand rows. It also means production needs no always-on worker
([ADR-0002](docs/adr/0002-schedule-outside-the-compute.md)).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/tick-dark.svg">
  <img alt="A scheduler (GitHub Actions cron in production, the compose ticker locally) calls POST /tick on the control plane, which always returns inside budget_ms. The control plane claims work_item rows under FOR UPDATE SKIP LOCKED and fans them out to five handlers: ingest and resolve, embed and score, generate and gate, send, poll and reply, and retain, erase and alert. Their output goes back into work_item as new rows, never as a direct call." src="docs/assets/readme/tick-light.svg" width="100%">
</picture>

### The life of one letter

Here is the same path from your side: what you do, what the system writes, and
where it waits for the next tick instead of acting on its own.

```mermaid
sequenceDiagram
    autonumber
    actor You
    participant Web as Web client
    participant API as API
    participant DB as Postgres
    participant Tick as Scheduler (POST /tick)

    You->>Web: email address
    Web->>API: POST /auth/magic-link
    API-->>You: one-time sign-in link
    You->>API: GET /auth/callback
    API-->>Web: HttpOnly session + CSRF cookie
    You->>Web: paste résumé (S1)
    Web->>API: POST /profile
    API->>DB: profile v1, the text discarded
    Tick->>API: claim score · generate · gate
    API->>DB: scored list, drafts with bindings and gate verdicts
    You->>Web: open the queue (S4), read the evidence
    You->>Web: ⏎ approve
    Web->>API: POST /draft/{id}/approve (Idempotency-Key)
    API->>DB: draft → approved + outbox row, one commit
    Tick->>API: claim send — window, warmup, lifetime cap
    API->>DB: sent, bounced, suppressed — or uncertain, for a person
    Tick->>API: poll replies
    API->>DB: reply classified — a referral becomes a new draft
```

### The gate stack

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/gates-dark.svg">
  <img alt="Eight gates a draft passes in order. G1 structural, G2 phrase blocklist, G5 fact currency and G7 swap test decide. G3 burstiness and G4 specificity are telemetry only. G6 entailment decides as word coverage until ENTAILMENT_PROVIDER=nli, and G8 perplexity abstains until PERPLEXITY_PROVIDER is set. On any rejection the draft is regenerated from the same facts or held for a person." src="docs/assets/readme/gates-light.svg" width="100%">
</picture>

A gate can **refuse** a draft. No gate can rewrite one. A draft that fails is
either regenerated from the same facts or held for a person. It is never edited
until it passes.

| Gate | Checks | In a default checkout |
|---|---|---|
| **G1** | Structure: length, shape, a real ask | **Decides** |
| **G2** | Phrase blocklist (`blocklist@v7`) | **Decides** |
| **G3** | Burstiness | Telemetry only. §8.10 measured it working backwards, so it never decides |
| **G4** | Specificity | Telemetry only, for the same reason |
| **G5** | Fact currency, re-read from the ledger at approve time | **Decides** |
| **G6** | Entailment | Decides, but by **word coverage** rather than NLI until `ENTAILMENT_PROVIDER=nli` |
| **G7** | Swap test: would this letter fit anyone else? | **Decides** |
| **G8** | Perplexity | **Abstains** until `PERPLEXITY_PROVIDER` is set |

> [!IMPORTANT]
> G6 and G8 are where this repository falls furthest short of the product the
> documentation describes. That is stated here so nobody has to find it out
> later. [`.env.example`](.env.example) lists all eight provider switches and
> what each one changes when it is turned on.

---

## The screens

Six of the nine screens in [§5](BLUEPRINT.md) are built. Each image below,
up to the last row, is a CI baseline. CI renders it in a pinned browser in both
themes, checks it has zero axe violations, and checks that every enforced
colour-token pair meets the contrast floor.

> [!NOTE]
> **These screenshots are the same files CI diffs.** Rule 5 of the design gate
> photographs every screen in both themes against
> [`web/visual/baselines/`](web/visual/baselines/) and fails the build on any
> difference, so an image here can't quietly drift from the product. Your
> GitHub theme decides whether you see the light or the dark render.

### S4 · Review: the letter, and why each line is there

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="web/visual/baselines/dark/s4-review-linux.png">
  <img alt="The draft review screen: a five-line letter with each claim underlined, the two facts it is bound to on the right, and nine checks with one failing." src="web/visual/baselines/light/s4-review-linux.png">
</picture>

<p align="center"><sub>
Every underlined span is bound to the evidence beside it.
<code>2 of 3 facts used</code> and <code>1 considered, not used</code> are counted, not claimed.
</sub></p>

The letter appears line by line, with the evidence beside it, every check's
score, and one key for each decision: `⏎` approves, `r` regenerates, `x` marks
a line (`⌘Z` takes the mark back). This screen is set up so that you approve
the letter only after reading what it rests on.

<table>
<tr>
<td width="50%" valign="top">

**S0 · Connect.** There is no password. The sign-in link opens your session and
takes you straight to the next step: a new account lands on the résumé screen,
a returning one on the list.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="web/visual/baselines/dark/s0-connect-linux.png">
  <img alt="The sign-in screen: one email field and a magic-link button, with the connected mailbox and its warmup state below." src="web/visual/baselines/light/s0-connect-linux.png">
</picture>

</td>
<td width="50%" valign="top">

**S1 · Intake.** Each extracted field shows its confidence **and the characters
it came from**, so you can fix a wrong reading instead of arguing with it. The
résumé text is measured and then discarded, and writing samples are never stored.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="web/visual/baselines/dark/s1-intake-linux.png">
  <img alt="The intake screen: a résumé paste area, writing samples, and the extracted fields each with a confidence and the character span it came from." src="web/visual/baselines/light/s1-intake-linux.png">
</picture>

</td>
</tr>
<tr>
<td width="50%" valign="top">

**S2 · The list.** Each row leads with **why**, not who: *"same Go and Postgres
stack · raised seed three weeks ago · hiring a backend engineer."* The
thin-evidence tier is folded away and labelled *we don't recommend writing*.
The list is virtualised and tested at 220,347 rows.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="web/visual/baselines/dark/s2-list-linux.png">
  <img alt="The candidate list grouped into strong match, worth a look and thin evidence, each row leading with its warrant rather than a name." src="web/visual/baselines/light/s2-list-linux.png">
</picture>

</td>
<td width="50%" valign="top">

**S4 · The queue.** When there is nothing to review, the queue says **Queue
clear** and points you to the next thing to do.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="web/visual/baselines/dark/s4-queue-linux.png">
  <img alt="The review queue, empty, reading Queue clear with a link to find someone to write to." src="web/visual/baselines/light/s4-queue-linux.png">
</picture>

</td>
</tr>
<tr>
<td width="50%" valign="top">

**S5 · Sent.** Each message is sent exactly once or shown as uncertain. A
message whose outcome can't be determined is **not** retried quietly: it is
counted in a banner and waits for a person to decide.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="web/visual/baselines/dark/s5-outbox-linux.png">
  <img alt="The outbox table with state, attempts and outcome per message, and a banner counting messages with no determinable outcome." src="web/visual/baselines/light/s5-outbox-linux.png">
</picture>

</td>
<td width="50%" valign="top">

**S8 · Settings.** A send window means nothing until you know whose nine
o'clock it is, so the timezone sits right beside it. The daily target can't
exceed the mailbox's warmup ceiling, and the screen tells you so instead of
accepting a number it would ignore.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="web/visual/baselines/dark/s8-settings-linux.png">
  <img alt="Settings: sending days, a send window with its timezone, a daily target, a signature and a never-mention list." src="web/visual/baselines/light/s8-settings-linux.png">
</picture>

</td>
</tr>
</table>

### Beyond the baselines: keyboard, redaction, and the phone

These three come from the same screen stories (fixture data, no network) in a
real Chromium. They are **not** CI baselines, because they show interactions the
visual diff doesn't capture.

<table>
<tr>
<td width="50%" valign="top">

**`⌘K` opens the palette.** It lists every screen, plus the current screen's
own key bindings. The status bar reads from the same registry, so no shortcut
is hidden.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/palette-dark.png">
  <img alt="The command palette open over the review screen, listing six destinations and the screen's own key bindings." src="docs/assets/readme/palette-light.png">
</picture>

</td>
<td width="50%" valign="top">

**`Alt+R` runs the redaction test.** It blanks out every name and number. What
is left shows how much of the letter was written *only for this person*:
*"Redaction on. 30 of 54 words survive."*

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/redaction-dark.png">
  <img alt="The draft with its proper nouns and numbers blanked out and a toast reading Redaction on, 30 of 54 words survive." src="docs/assets/readme/redaction-light.png">
</picture>

</td>
</tr>
</table>

<table>
<tr>
<td width="34%" valign="top">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/mobile-list-dark.png">
  <img alt="The candidate list at 375 pixels wide: an icon nav across the top, and each row's full reason above the name, role and evidence strip." src="docs/assets/readme/mobile-list-light.png">
</picture>

</td>
<td valign="top">

**At 375 px,** the sidebar turns into a row of icons and each candidate stacks
vertically: the full reason first, free to wrap, then name and role, then the
evidence strip. CI's reachability check runs at this width and asserts that
nothing overflows and that every nav target meets WCAG 2.2 SC 2.5.8.

**Not built yet:** S3 (person and company provenance), S6 (draft forensics),
S7 (the field), and S5's full reply graph. The endpoints `GET /threads`,
`GET /thread/{id}` and `GET /replies/graph` exist and are tested, but no screen
uses them yet. [`docs/23`](docs/23-release-readiness-gaps.md) tracks each one.

</td>
</tr>
</table>

---

## Quick start

**You need** Docker with Compose v2, and nothing else. The database, the
migrations, the API, the client and a local scheduler all run in containers.

```bash
cp .env.example .env     # fill in TICK_TOKEN and POSTGRES_PASSWORD
docker compose up --build
```

| Service | URL | What it is |
|---|---|---|
| `web` | http://localhost:5173 | the React client (Vite dev server, live reload) |
| `api` | http://localhost:8000 | the API; `GET /health` shows how every switch below is set |
| `db` | `localhost:55433` | Postgres 16 with `pgvector`, `ltree`, `pg_trgm` |
| `ticker` | — | calls `POST /tick` every minute; the local stand-in for `tick.yml` |
| `migrate` | — | runs `alembic upgrade head` once, then exits |
| `seed` | — | loads the committed sample in `data/seed/` — 131 Indian YC startups and their current founders — then exits; a second `up` finds it loaded and does nothing |

Then open the client, ask for a sign-in link, and follow it. In this development
setup the link appears on screen instead of being emailed. Paste a résumé and the
list has real companies on it within a couple of minutes.

Letters are written by a template until you choose a model, so nothing above
needs a key or a download. For a local model, with no key and nothing leaving
the machine:

```bash
COMPOSE_PROVIDER=ollama REPLY_CLASSIFIER=ollama \
  docker compose --profile local-model up --build
```

That adds an Ollama server and pulls `OLLAMA_MODEL` (default
`qwen2.5:7b-instruct`, about 4.7 GB) before the API asks it for anything.
`COMPOSE_PROVIDER=groq` with `GROQ_API_KEY` in `.env` is the hosted path.

> [!TIP]
> **Ports already taken?** Set `API_PORT`, `WEB_PORT` or `DB_PORT` in `.env`, or
> on the command line: `API_PORT=8010 WEB_PORT=5180 docker compose up`.
> `CORS_ORIGINS` and `VITE_API_BASE` are worked out from those values, so the
> API and the client can't end up pointing at different ports.

> [!WARNING]
> **This setup is for development and self-hosting, not production.** Two
> settings would be wrong on any reachable host, and both are commented in the
> file. `AUTH_LINK_IN_RESPONSE=true` returns the sign-in link in the response
> body. `COOKIE_SECURE=false` has to be false here, because browsers don't send
> a `Secure` cookie over plain HTTP. `SEND_ENABLED` is absent, which means false,
> and a test fails if it ever appears in the file. `INGEST_ENABLED` is off, so a
> fresh stack crawls no one's site until you turn it on.

[`docs/24-deployment.md`](docs/24-deployment.md) covers deployment. The second
half of `.env.example` lists every setting a real host needs, including the
eight that decide whether this generates real letters or fills in a template.
It also covers the repository variables that switch on the scheduled tick and
the nightly backup (`TICK_ENABLED`, `BACKUP_ENABLED`; both off until set) and
the public site's three build settings.

---

## Development

<table>
<tr>
<td width="50%" valign="top">

**The backend on its own**: Python 3.12, plus Postgres 16 with `pgvector`,
`ltree` and `pg_trgm`.

```bash
cd api
python -m venv .venv
.venv/bin/pip install -r requirements.dev.txt
.venv/bin/pip install --no-deps -e .
bash ../ops/pg.sh up        # starts Postgres, prints the DSN
export DATABASE_URL=...  TICK_TOKEN=...
.venv/bin/python -m alembic upgrade head
.venv/bin/python -m pytest
```

</td>
<td width="50%" valign="top">

**The client on its own**: Node, run against a running API.

```bash
cd web
npm ci
npm run dev                 # set VITE_API_BASE
npm test                    # 117 tests
npm run typecheck
node scripts/gate.mjs       # all five design rules
npx playwright test --update-snapshots
                            # after a deliberate visual change
```

</td>
</tr>
</table>

`margin/config.py` has **no default** for `DATABASE_URL` or `TICK_TOKEN`, so the
process won't start until you set them, rather than guessing. The test suite
needs a real Postgres. Nothing mocks the database, because most of what the tests
check is a constraint the database itself enforces.

> [!NOTE]
> **Without `DATABASE_URL`, the suite refuses to run** rather than skipping its
> database tests and exiting 0, which it used to do. `pytest -m no_db` runs the
> part that needs no database: the manifests and the contract checks. The trap
> and its fix are recorded in
> [`docs/23`](docs/23-release-readiness-gaps.md) P1.1.

<details>
<summary><b>Regenerating the diagrams in this README</b></summary>
<br>

The SVG diagrams in this file, and the film poster, come from one script with no dependencies.
Its colours are the shipped tokens in
[`web/src/tokens/tokens.css`](web/src/tokens/tokens.css), so each diagram
matches the CI screenshots beside it in both themes:

```bash
python docs/assets/readme/make_diagrams.py
```

</details>

---

## What CI enforces

Every change runs all of these. They mean something only together:

```text
All checks passed!                                            (ruff)
Success: no issues found in 101 source files                  (mypy)
1457 passed, 1 skipped                                        (pytest, with a database)
No new upgrade operations detected.                           (alembic check)
ok  Appendix B and appendix_b.lock.json match
    `alembic upgrade head` (38 tables)                        (schema_summary)
ok  13 migration(s) unchanged since they were frozen          (freeze_migrations)
117 passed                                                    (vitest)
PASS  5 of 5 rules enforced; 1 extra check beyond §6.6        (gate.mjs)
INF no leaks found                                            (gitleaks, whole history)
```

The one skip is the import sweep inside the built image, which needs Docker:
`docker build -f api/Dockerfile -t inreach-api:local .`, then run the suite with
`MARGIN_DOCKER_TESTS=1`.

The same `gitleaks` scan runs before each commit if you install the hook
(`pip install pre-commit && pre-commit install`; it is in
[`.pre-commit-config.yaml`](.pre-commit-config.yaml)).

The design gate has five rules, and each one fails the build:

| Rule | What it checks | Fails the build when |
|---|---|---|
| **1 · stylelint** | the ban list, applied mechanically | a raw colour, spacing or radius value skips its token |
| **2 · axe-core** | every screen story | there is even one accessibility violation |
| **3 · contrast** | 64 enforced token pairs, in both themes | any pair falls below the §3.9 floor |
| **4 · budgets** | the gzipped route bundles | the initial route goes over its §6.4 budget |
| **5 · visual** | every screen in light and dark, pixel-diffed, plus a reachability check at 375 px | anything changes that wasn't deliberately re-baselined |

---

## Status — measured, and what the measurement misses

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/milestones-dark.svg">
  <img alt="A timeline of milestones M0 to M11. M0, M5 and M9 pass. M1, M2, M4 and M10 pass with a limit stated. M3, M6 and M7 have a clause unrun, not passed. M8 reports pass false. M11 is in progress." src="docs/assets/readme/milestones-light.svg" width="100%">
</picture>

**Eleven milestones are closed** (M0 to M10). Each has an exit test that someone
other than its author can run, and an exit report that records what was measured
**and what the measurement leaves out**. **M11**, which covers the security
perimeter and deployment, is in code but not finished. It has no exit report,
and nothing below claims otherwise.

| | Milestone | Exit test | |
|---|---|---|---|
| **M0** | Foundations | `/tick` advances work unattended for 72 h · nightly backup green and restored once · the CI design gate · Alembic forward-only with the Appendix B diff | **[report](docs/milestones/m0-exit-report.md)** |
| **M1** | Data | 150k companies with ≥3 facts each · DPIIT, YC, MCA, RSS with watermarks · ER with `er_decision` and a review queue | **[report](docs/milestones/m1-exit-report.md)** |
| **M2** | Founder emails | 100 real founders through the full waterfall · the six-status distribution by mail provider · one `confirmed` address traced to its artefact | **[report](docs/milestones/m2-exit-report.md)** |
| **M3** | Retrieval | hybrid fusion, cross-encoder rerank, MMR · Recall@20 ≥ 0.80 on E1 | **[report](docs/milestones/m3-exit-report.md)** |
| **M4** | Account layer | sign-in, mailbox connect, revoke verified at Google, per-user quota · RLS asserted against a second user | **[report](docs/milestones/m4-exit-report.md)** |
| **M5** | Profile intake | E1 field-level F1 ≥ 0.90 · a correction bumps `profile.version` and stales the right scores · raw samples discarded | **[report](docs/milestones/m5-exit-report.md)** |
| **M6** | Generation | 40 golden drafts with correct bindings · G1–G8 calibrated against E2 | **[report](docs/milestones/m6-exit-report.md)** |
| **M7** | Review interface | 10 drafts reviewed by a person who did not build it · S2 virtualised, S4, the keymap registry, the palette | **[report](docs/milestones/m7-exit-report.md)** |
| **M8** | Delivery | 20 messages, 0 duplicates, 0 uncertain · SPF/DKIM/DMARC · one-click unsubscribe from a real client · bounce taxonomy | **[report](docs/milestones/m8-exit-report.md)** |
| **M9** | Replies | a reply ingested, classified, and a referral chained into a new warranted draft · out-of-office correctly not counted | **[report](docs/milestones/m9-exit-report.md)** |
| **M10** | Operate | 14 days unattended · the six-number dashboard and four alerts · retention running · DPDP erasure with tombstones · the four legal documents | **[report](docs/milestones/m10-exit-report.md)** |
| **M11** | Perimeter & deploy | CORS for the credentialed case · rate limits · CSRF double submit · the lifetime cap · a lockfile and an image that boots · S0, S1 and S8 | *in progress* |

Each report opens with what it could **not** establish, because that's the part
worth reading:

<details>
<summary><b>What each milestone could not establish</b> (click to expand)</summary>
<br>

- **M1** passes three of five sub-tests outright and two with a limit stated in
  full. The review queue is empty because no signal in this corpus lands in the
  0.55–0.90 band. And 150,000 rows need 625.7 MB, against the free tier's 500 MB.
- **M2**'s main finding is that the expensive half of the waterfall can't pay
  for itself on this population. 87 of 100 domains sit behind a provider that
  answers the same way for a real mailbox and a made-up one. No `RCPT TO` was
  sent, because port 25 is blocked where this was built.
- **M3**'s gate is **unrun, not passed.** "Recall@20 ≥ 0.80 on E1" needs human
  relevance judgements, and E1 doesn't exist. Here is what could be measured.
  The cross-encoder improves R@1 by +0.066 [+0.044, +0.088] over fusion. MMR has
  no measurable cost at k=8. The rerank missed its 150 ms budget by 13.7×.
- **M4** passes four criteria and honestly fails one. "Revoke verified at
  Google" was checked against a stub, because nothing here has ever held a real
  OAuth grant.
- **M5**'s F1 passes, with a stated bias. The extractor's own author wrote the
  labelled set, and the extractor now scores 1.000 on it, so the set no longer
  tells good from bad.
- **M6**'s second clause is **unrun**. "Calibrated against E2" needs 80 real
  cold emails collected with permission, and there is no such corpus here. Two
  of the eight gates also don't decide anything: G8 abstains because there is no
  independent perplexity scorer, and G6 runs an offline word-overlap check
  instead of NLI.
- **M7**'s first clause is **unrun**: nobody outside this repository has opened
  these screens. The other half did land: S2 (virtualised and tested at 220,347
  rows), S4, the keymap registry, the palette, and **all five rules of the §6.6
  design gate**.
- **M8** reports itself as `"pass": false`. 20 messages left the outbox with 0
  duplicates and 0 uncertain rows, and a real Gmail bounce notice (DSN) reaches
  the pattern table. But the sender is a `.invalid` domain, which can never
  publish SPF. **Nothing in this repository has ever sent an email.**
- **M9** passes every clause, but the two things that would make it trustworthy
  haven't been run. No mailbox has ever been polled: `REPLY_INBOX` defaults to
  reading `.eml` files from a directory. And the classifier has no accuracy
  figure, because the ~200 labelled replies it needs can't exist until real
  mail arrives.
- **M11** has no report yet. What it changed is in the
  [changelog](CHANGELOG.md) and checked by
  [`docs/24-deployment.md`](docs/24-deployment.md), whose first line says the
  product **is deployable and has not been deployed**.

</details>

> [!IMPORTANT]
> **The honest summary:** the backend is close to done, and the product is not.
> [`docs/23-release-readiness-gaps.md`](docs/23-release-readiness-gaps.md) has
> the full list, sorted by severity. It audits what was actually built, not
> what was planned.

---

## Constraints this repository enforces

These aren't goals written in a document. Each one is a test or a hook that
fails the build.

<table>
<tr>
<td width="50%" valign="top">

**No keys in the repository, ever.** `.env.example` documents the shape of the
environment, and a test fails the build if any key in it has a value. Keys only
reach the process through the environment.

**No emails to real founders.** `assertSendable()` refuses by default unless an
address is on an allowlist, and `SEND_ENABLED` stays `false` until a person
decides otherwise. `/health` shows which way it is set.

**No scraping that breaks a site's terms.** No LinkedIn, no Wellfound.
`www.data.gov.in/robots.txt` disallows every agent, so that portal is never
crawled. [ADR-0003](docs/adr/0003-registry-access-and-the-eligibility-proxy.md)
records what each Indian registry offers and which route in is the legal one.
Politeness is enforced in code, not left to policy: RFC 9309 longest-match
robots rules, `Content-Signal`, a per-host token bucket, conditional GET, and
`Retry-After`.

**No mailbox is stored from the MCA register.** Ingestion keeps only domains
that aren't free-mail providers. The committed fixture was redacted when it was
collected, and no evidence span quotes an address.

</td>
<td width="50%" valign="top">

**The fact ledger is append-only.** `fact_id` is
`sha256(predicate|subject|object|source_url)`, and the only column ever
updated is `retracted_at`. A merge in entity resolution is resolved when it is
read, not by editing rows. No fact is ever re-pointed, so `fact_id` stays stable
and undoing a merge costs nothing.

**A recipient can always leave.** Every email has RFC 8058 one-click
unsubscribe. That route is the only one that doesn't need an
`Idempotency-Key`, because turning an unsubscribe into a `428` error would be a
dark pattern dressed up as compliance.

**Erasure is real.** DPDP erasure writes a tombstone, so a deleted person is
refused if ingestion finds them again, instead of being quietly added back.

**The interface never promises what it can't do.** Undo is offered only where
it can actually be done (`web/tests/resilience.test.tsx`). A refusal that names
the next step is shown as that step, and a real fault keeps its trace id.

</td>
</tr>
</table>

---

## Repository layout

```text
InReach/
├── api/                  the control plane, the schema of record, and every stage of the pipeline
│   ├── margin/           ingest · facts · er · emails · retrieval · profile · generate · deliver · replies · ops
│   ├── migrations/       12 forward-only migrations, frozen by hash
│   └── tests/            73 test modules, run against a real Postgres
├── web/                  the React client and the five-rule design gate
│   ├── src/screens/      s0-connect · s1-intake · s2-list · s4-review · s5-outbox · s8-settings
│   └── visual/baselines/ the screenshots CI diffs, and this README shows
├── docs/                 25 numbered design documents, ADRs, milestone reports, legal
├── eval/                 the retrieval and gate harnesses, with committed results
├── ops/                  backup, manifest, restore drill, pruner, the soak harness
└── .github/workflows/    ci.yml · tick.yml · backup.yml
```

| Tree | Holds | Specified by |
| --- | --- | --- |
| [api/](api/) | the control plane (`POST /tick`), the 38-table schema of record, 13 migrations, four ingest adapters, the fact ledger, entity resolution, generation and its gate stack, the send path, the reply loop · about 37,800 lines across 73 test modules | §7, §11.13, Appendix B |
| [web/](web/) | the React client (S0, S1, S2, S4, S5, S8, the keymap registry, the palette) and the five-rule CI design gate · 117 tests | §6, §6.6 |
| [docs/](docs/) | the design language, screens, components, flow and voice, art direction, the gap register, deployment | §6 |
| [docs/adr/](docs/adr/) | five decision records, each closing a numbered gap | Appendix F |
| [eval/](eval/) | the retrieval and gate harnesses, and the committed results | §8 |
| [ops/](ops/) | backup, manifest, restore drill, pruner, the soak harness | §9.9, §10.2 |
| [.github/workflows/](.github/workflows/) | `ci.yml`, `tick.yml`, `backup.yml` | §6.6, §7.2, §9.9 |

---

## Tech stack

| Layer | Choice | Why this and not the obvious alternative |
|---|---|---|
| **API** | Python 3.12 · FastAPI · SQLAlchemy · Alembic | forward-only migrations frozen by hash, so a shipped schema can't drift |
| **Database** | PostgreSQL 16 · pgvector · ltree · pg_trgm | text, vector and taxonomy search in one transactional store, with no second index to fall out of sync |
| **Work queue** | `work_item` + `FOR UPDATE SKIP LOCKED` | the queue is a table, so every stage's output outlives the process that wrote it |
| **Security** | row-level security · magic links · CSRF double submit | the database enforces isolation, and a test checks it against a second user |
| **Client** | React 19 · TanStack Router, Query, Virtual · cmdk | typed routes with filter state in the URL; a list virtualised to 220k rows |
| **Design system** | CSS custom-property tokens · stylelint · axe-core · Playwright | the design rules run as a build step, not as review comments |
| **Operations** | Docker Compose · GitHub Actions cron | a scheduled `POST /tick` instead of an always-on worker, so it fits a free tier |

---

## Documentation map

The README is the summary. The reasoning lives in these documents:

| If you want to know… | Read |
|---|---|
| what the product is for, and why it ranks on warrant | [01 · Product thesis](docs/01-product-thesis.md) · [20 · The field](docs/20-the-field.md) · [PLAN.md](PLAN.md) |
| how the system is put together | [02 · Architecture](docs/02-architecture.md) · [03 · Data model](docs/03-data-model.md) · [BLUEPRINT.md](BLUEPRINT.md) |
| where the data comes from, and how founders are found | [04 · Ingestion](docs/04-ingestion.md) · [21 · Founder emails](docs/21-founder-emails.md) |
| how candidates are ranked | [05 · Matching & ranking](docs/05-matching-ranking.md) |
| how a letter is written and checked | [06 · Email engine](docs/06-email-engine.md) · [08 · LLM engineering](docs/08-llm-engineering.md) · [09 · Evaluation](docs/09-evaluation.md) |
| how it sends, and what it does with replies | [07 · Sending & replies](docs/07-sending-replies.md) |
| how it is run, secured and paid for | [10 · Observability & ops](docs/10-observability-ops.md) · [11 · Security & compliance](docs/11-security-compliance.md) · [12 · Costs & scale](docs/12-costs-scale.md) · [24 · Deployment](docs/24-deployment.md) |
| how it looks and feels, and why | [15 · Design language](docs/15-design-language.md) · [16 · Screens](docs/16-screens.md) · [17 · Components](docs/17-components.md) · [18 · Flow & voice](docs/18-flow-and-voice.md) · [19 · Art direction](docs/19-art-direction.md) |
| how it is tested | [13 · Testing](docs/13-testing.md) |
| what is still missing | [23 · Release readiness](docs/23-release-readiness-gaps.md) · [22 · Completeness audit](docs/22-product-completeness-audit.md) · [14 · Roadmap](docs/14-roadmap.md) |
| why a specific decision was made | [ADR-0001 … 0005](docs/adr/) |
| the legal terms | [Terms](docs/legal/terms.md) · [Privacy](docs/legal/privacy.md) · [Data processing](docs/legal/data-processing.md) · [Acceptable use](docs/legal/acceptable-use.md) |

---

## A note on the name

The product is **InReach**. It was called *Margin* before the rename, and the
Python package, the databases and `margin-web` still say `margin` on purpose.
`MANIFEST.sha256` and `appendix_b.lock.json` pin the shipped migrations and the
reflected schema under a forward-only rule, so renaming them would cost far more
than a cosmetic change is worth. A product name and an import path are allowed
to differ. [docs/18](docs/18-flow-and-voice.md) records the decision.

## Licence

[MIT](LICENSE). Every dependency in [§4 of BLUEPRINT.md](BLUEPRINT.md) already
carries this licence, so there is nothing to reconcile. Two things fall outside
it, and neither is bundled here. The three typefaces ([§3.2](BLUEPRINT.md)) are
OFL 1.1 and are referenced rather than committed. And the reference material
described below isn't ours to license.

## Not in this repository

Three things are left out: saved copies of the reference tool's pages, the 11 MB
YC fetch cache under `eval/_cache/`, and the assignment brief. The first is
someone else's content to redistribute. The second can be fetched again and
pointed elsewhere with `E0_CACHE`. The third isn't ours to publish. The analysis
that used all three is committed, and [.gitignore](.gitignore) explains the
reasoning.

<br>

<div align="center">
<sub>Every claim in this README can be checked against the repository. That is the point.</sub>
</div>
