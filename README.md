<div align="center">

# InReach

### A cold-outreach system that can prove every sentence it writes.

Outreach to Indian startup founders, where the ask is a job and the recipient
owes you nothing. Every claim in a generated draft is bound to a stored fact,
every fact to a source URL and an evidence span — and anything that cannot be
bound does not get written.

[![CI](https://github.com/pranavpanchal1326/InReach/actions/workflows/ci.yml/badge.svg)](https://github.com/pranavpanchal1326/InReach/actions/workflows/ci.yml)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-0f766e.svg)](LICENSE)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776ab.svg?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688.svg?logo=fastapi&logoColor=white)
![PostgreSQL 16 + pgvector](https://img.shields.io/badge/PostgreSQL_16-pgvector-4169e1.svg?logo=postgresql&logoColor=white)
![React 19](https://img.shields.io/badge/React-19-149eca.svg?logo=react&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-strict-3178c6.svg?logo=typescript&logoColor=white)

**[Blueprint](BLUEPRINT.md)** ·
**[Engineering plan](PLAN.md)** ·
**[Gap register](docs/23-release-readiness-gaps.md)** ·
**[Deployment](docs/24-deployment.md)** ·
**[Changelog](CHANGELOG.md)**

</div>

<br>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="web/visual/baselines/dark/s4-review-linux.png">
  <img alt="The draft review screen: a five-line letter with each claim underlined, the two facts it is bound to on the right, and nine checks with one failing." src="web/visual/baselines/light/s4-review-linux.png">
</picture>

<p align="center"><sub>
The review screen. Every underlined span is bound to the evidence beside it;
<code>2 of 3 facts used</code> and <code>1 considered, not used</code> are counted, not claimed.
</sub></p>

> [!NOTE]
> **These screenshots are the files CI diffs.** Rule 5 of the design gate
> photographs each screen in both themes against
> [`web/visual/baselines/`](web/visual/baselines/) and fails the build on any
> difference — so a README image cannot quietly stop matching the product.
> Your GitHub theme picks the light or dark render.

---

## Contents

- [At a glance](#at-a-glance)
- [Why not rank on who you know](#why-not-rank-on-who-you-know)
- [How it works](#how-it-works)
- [The screens](#the-screens)
- [Quick start](#quick-start)
- [Development](#development)
- [What CI enforces](#what-ci-enforces)
- [Status — measured, and what the measurement misses](#status--measured-and-what-the-measurement-misses)
- [Constraints this repository enforces](#constraints-this-repository-enforces)
- [Repository layout](#repository-layout)
- [Tech stack](#tech-stack)
- [A note on the name](#a-note-on-the-name) · [Licence](#licence)

---

## At a glance

<table>
<tr>
<td align="center" width="25%"><h3>11</h3>milestones closed<br><sub>M0–M10, each with an exit report · M11 in progress</sub></td>
<td align="center" width="25%"><h3>1,426</h3>backend tests<br><sub>against a real Postgres, no DB mocks</sub></td>
<td align="center" width="25%"><h3>105</h3>client tests<br><sub>plus a five-rule design gate</sub></td>
<td align="center" width="25%"><h3>38</h3>tables<br><sub>12 forward-only migrations, schema-locked</sub></td>
</tr>
<tr>
<td align="center"><h3>8</h3>generation gates<br><sub>a gate may refuse; none may rewrite</sub></td>
<td align="center"><h3>6 / 9</h3>screens built<br><sub>both themes, zero axe violations</sub></td>
<td align="center"><h3>4</h3>public sources<br><sub>DPIIT · YC · MCA · company RSS</sub></td>
<td align="center"><h3>0</h3>emails ever sent<br><sub><code>SEND_ENABLED</code> is off by default</sub></td>
</tr>
</table>

---

## Why not rank on who you know

The reference tool for this problem, Mapped, ranks on *biographical
coincidence* — its demo's `Connection` column reads "Men's Lacrosse". That
works for investment-banking recruiting, where the ask is a coffee chat and the
currency is tribal affiliation. It does not transfer to Indian startups, where
the ask is a job and the recipient has no alumni obligation to the sender.

So InReach ranks on **warrant** instead: a reason the message is worth the
founder's time, traceable to something the company actually did. [§1 of
PLAN.md](PLAN.md) argues the case; this is not a clone.

| | Ranking on affiliation | Ranking on **warrant** |
|---|---|---|
| The question | *Who do we both know?* | *What did this company do that I can speak to?* |
| The evidence | A shared school or club | A fact with a source URL and the span it came from |
| When it is wrong | Invisibly — the letter still reads well | Visibly — the binding is missing and the sentence is not written |
| What a reader can check | Nothing | Every underlined claim, one click from its source |

---

## How it works

### What happens to one founder

From a registry row to a letter a person approved. Nothing in this path is
inferred at send time — every arrow is a row written to a table that outlives
the process that wrote it.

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

### One rule holds it together

**Nothing calls the next stage directly** ([§7.1](BLUEPRINT.md)). Every stage
writes rows to `work_item`; a worker claims them under
`FOR UPDATE SKIP LOCKED`. That is why a single scheduled `POST /tick` is the
only entry point, and why a tick returns inside its budget whether the queue
is empty or holds a hundred thousand rows.

```mermaid
flowchart LR
    CRON["scheduler<br/>GitHub Actions in production<br/>the compose ticker locally"] -->|"POST /tick<br/>bearer token"| TICK["control plane"]
    TICK --> LEASE[("work_item<br/>FOR UPDATE SKIP LOCKED<br/>lease · attempts · budget")]
    LEASE --> H1["ingest · resolve"] & H2["embed · score"] & H3["generate · gate"] & H4["send · poll · reply"] & H5["retain · erase · alert"]
    H1 & H2 & H3 & H4 & H5 -->|"new rows"| LEASE
    TICK -->|"returns inside budget_ms, always"| CRON
```

### The life of one letter

The same path from the person's side — what they do, what the system writes,
and where it waits for a tick rather than acting on its own.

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

### The gate stack, and what it is allowed to do

A gate may **refuse**. No gate may rewrite. A draft that cannot pass is held
for a person or regenerated from the facts — it is never edited into
compliance, because a letter softened until it passed is a letter nobody
checked.

```mermaid
flowchart TD
    D["draft"] --> G1["G1 structural — length, shape, a real ask"]
    G1 --> G2["G2 phrase blocklist — the tells"]
    G2 --> G3["G3 burstiness · G4 specificity<br/><i>telemetry: measured, not deciding</i>"]
    G3 --> G5["G5 fact currency — is this still true?"]
    G5 --> G6["G6 NLI entailment — does the fact support the sentence?"]
    G6 --> G7["G7 swap test — would this read the same to anyone else?"]
    G7 --> G8["G8 perplexity — the strongest single signal"]
    G8 --> OUT{{"pass → review queue<br/>reject → regenerate or hold"}}
```

What each gate does **in a default checkout**, as `GET /health` reports it:

| Gate | Checks | Default behaviour | |
|---|---|---|---|
| **G1** | Structure — length, shape, a real ask | Decides | 🟢 |
| **G2** | Phrase blocklist (`blocklist@v7`) | Decides | 🟢 |
| **G3** | Burstiness | Telemetry — measured inverted in §8.10, so it never decides | ⚪ |
| **G4** | Specificity | Telemetry — same reason | ⚪ |
| **G5** | Fact currency, re-read from the ledger at approve time | Decides | 🟢 |
| **G6** | Entailment | Decides, but as **word coverage**, not NLI, until `ENTAILMENT_PROVIDER=nli` | 🟡 |
| **G7** | Swap test — would this letter fit anyone else? | Decides | 🟢 |
| **G8** | Perplexity | **Abstains** until `PERPLEXITY_PROVIDER` is set | 🟡 |

> [!IMPORTANT]
> G6 and G8 are the largest distance between this repository and the product
> the documentation describes, and it is stated here rather than discovered
> later. [`.env.example`](.env.example) lists all eight provider switches and
> what each becomes when it is turned on.

---

## The screens

Six of the nine screens in [§5](BLUEPRINT.md) are built. Every image in this
section's first six panels is a CI baseline, rendered in a pinned browser in
both themes, with zero axe violations and every enforced token pair meeting
the contrast floor.

### S0 · Connect — sign in, then connect a mailbox

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="web/visual/baselines/dark/s0-connect-linux.png">
  <img alt="The sign-in screen: one email field and a magic-link button, with the connected mailbox and its warmup state below." src="web/visual/baselines/light/s0-connect-linux.png">
</picture>

No password. The link opens the session and puts you straight into the next
step — a new account lands on the résumé screen, a returning one on the list.

### S1 · Intake — your résumé is what everything is ranked against

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="web/visual/baselines/dark/s1-intake-linux.png">
  <img alt="The intake screen: a résumé paste area, writing samples, and the extracted fields each with a confidence and the character span it came from." src="web/visual/baselines/light/s1-intake-linux.png">
</picture>

Each extracted field shows its confidence **and the characters it came from**,
so a wrong reading is corrected rather than argued with. The text is measured
and discarded; the writing samples never persist.

### S2 · The list — three tiers, and the reason for each

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="web/visual/baselines/dark/s2-list-linux.png">
  <img alt="The candidate list grouped into strong match, worth a look and thin evidence, each row leading with its warrant rather than a name." src="web/visual/baselines/light/s2-list-linux.png">
</picture>

Every row leads with **why**, not who: *"same Go and Postgres stack · raised
seed three weeks ago · hiring a backend engineer."* The thin-evidence tier is
folded and labelled *we don't recommend writing*. Virtualised, and tested at
220,347 rows.

### S4 · Review — the queue, and the letter

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="web/visual/baselines/dark/s4-queue-linux.png">
  <img alt="The review queue, empty, reading Queue clear with a link to find someone to write to." src="web/visual/baselines/light/s4-queue-linux.png">
</picture>

An empty queue says **Queue clear** and names the next action. Opening a draft
gives the letter line by line, the evidence beside it, every check's number,
and one key per decision — `⏎` approve, `r` regenerate, `x` mark a line
(`⌘Z` takes the mark back).

### S5 · Sent — exactly once, or honestly uncertain

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="web/visual/baselines/dark/s5-outbox-linux.png">
  <img alt="The outbox table with state, attempts and outcome per message, and a banner counting messages with no determinable outcome." src="web/visual/baselines/light/s5-outbox-linux.png">
</picture>

A message whose outcome cannot be determined is **not** retried silently. It
is counted in a banner and waits for a person to adjudicate it.

### S8 · Settings — the rules you send under

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="web/visual/baselines/dark/s8-settings-linux.png">
  <img alt="Settings: sending days, a send window with its timezone, a daily target, a signature and a never-mention list." src="web/visual/baselines/light/s8-settings-linux.png">
</picture>

A send window is meaningless without knowing whose nine, so the timezone is
beside it. The daily target cannot exceed the mailbox's warmup ceiling, and
the screen says so rather than accepting a number it will ignore.

### Beyond the baselines — keyboard, redaction, and the phone

These three are captured from the same screen stories (fixture data, no
network) in a real Chromium, but they are **not** CI baselines: they show
interactions the visual diff does not photograph.

<table>
<tr>
<td width="50%" valign="top">

**`⌘K` — the palette.** Every screen, plus the current screen's own
keymap rendered as a list — the same registry the status bar reads, so no
shortcut is secret.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/palette-dark.png">
  <img alt="The command palette open over the review screen, listing six destinations and the screen's own key bindings." src="docs/assets/readme/palette-light.png">
</picture>

</td>
<td width="50%" valign="top">

**`Alt+R` — the redaction test.** Every name and number is blanked; what
survives is how much of the letter was written *only for this person*.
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

**375 px.** The sidebar becomes an icon row, and each candidate stacks:
the full reason first and allowed to wrap, then name and role, then the
evidence strip. CI's reachability check asserts at this width that nothing
overflows and every nav target meets WCAG 2.2 SC 2.5.8.

**Not built yet:** S3 (person and company provenance), S6 (draft forensics),
S7 (the field), and S5's full reply graph — `GET /threads`,
`GET /thread/{id}` and `GET /replies/graph` exist and are tested with no
interface over them. [`docs/23`](docs/23-release-readiness-gaps.md) tracks
each one.

</td>
</tr>
</table>

---

## Quick start

**Prerequisites:** Docker with Compose v2. Nothing else — the database, the
migrations, the API, the client and a local scheduler all run in containers.

```bash
cp .env.example .env     # fill TICK_TOKEN and POSTGRES_PASSWORD
docker compose up --build
```

| Service | URL | What it is |
|---|---|---|
| `web` | http://localhost:5173 | the React client, Vite dev server with live reload |
| `api` | http://localhost:8000 | the API; `GET /health` reports every switch below |
| `db` | `localhost:55433` | Postgres 16 with `pgvector`, `ltree`, `pg_trgm` |
| `ticker` | — | calls `POST /tick` every minute, the local stand-in for `tick.yml` |
| `migrate` | — | runs `alembic upgrade head` once, then exits |

Then open the client, ask for a sign-in link, and follow it — in this
development configuration the link is returned on screen rather than emailed.

> [!TIP]
> **Ports taken?** Set `API_PORT`, `WEB_PORT` or `DB_PORT` in `.env` (or on the
> command line: `API_PORT=8010 WEB_PORT=5180 docker compose up`).
> `CORS_ORIGINS` and `VITE_API_BASE` are derived from them, so the seam
> between the two halves cannot be left half-moved.

> [!WARNING]
> **This is development and self-host, not production.** Two settings are
> wrong anywhere reachable, and both are commented in the file:
> `AUTH_LINK_IN_RESPONSE=true` returns the sign-in link in the response body,
> and `COOKIE_SECURE=false` — which it must be, because a `Secure` cookie is
> not sent over plain HTTP. `SEND_ENABLED` is absent, and so false; a test
> forbids it from appearing there. `INGEST_ENABLED` is off, so a fresh stack
> crawls nobody's site until you ask it to.

[`docs/24-deployment.md`](docs/24-deployment.md) is the deployment document,
and `.env.example`'s second half is every setting a real host needs —
including the eight that decide whether this generates letters or fills in a
template.

---

## Development

### The backend alone

Postgres 16 with `pgvector`, `ltree` and `pg_trgm`; Python 3.12.

```bash
cd api
python -m venv .venv && .venv/bin/pip install -r requirements.dev.txt
.venv/bin/pip install --no-deps -e .
bash ../ops/pg.sh up                       # starts Postgres, prints the DSN
export DATABASE_URL=...  TICK_TOKEN=...
.venv/bin/python -m alembic upgrade head
.venv/bin/python -m pytest
```

`margin/config.py` has **no default** for `DATABASE_URL` or `TICK_TOKEN`: the
process refuses to start rather than run against a guess. The suite needs a
real Postgres — there are no mocks of the database, because most of what is
tested is a constraint the database enforces.

> [!CAUTION]
> **Without `DATABASE_URL` the suite skips 1,399 of its 1,426 tests and still
> exits 0.** A known trap, recorded in
> [`docs/23`](docs/23-release-readiness-gaps.md): a green exit code there
> covers the manifest checks and nothing else. CI is safe — its schema job has
> a service container — but a release script would not be.

### The client alone

```bash
cd web
npm ci
npm run dev                   # against a running api; set VITE_API_BASE
npm test                      # 105 tests
npm run typecheck
node scripts/gate.mjs         # all five rules of §6.6
npx playwright test --update-snapshots    # after a deliberate visual change
```

---

## What CI enforces

Every change runs these, and only together do they mean anything:

```
All checks passed!                                            (ruff)
Success: no issues found in 99 source files                   (mypy)
1426 passed                                                   (pytest, with a database)
No new upgrade operations detected.                           (alembic check)
ok  Appendix B and appendix_b.lock.json match
    `alembic upgrade head` (38 tables)                        (schema_summary)
ok  12 migration(s) unchanged since they were frozen          (freeze_migrations)
105 passed                                                    (vitest)
PASS  5 of 5 rules enforced; 1 extra check beyond §6.6        (gate.mjs)
```

The design gate's five rules:

| Rule | What it checks | Fails the build when |
|---|---|---|
| **1 · stylelint** | the ban list, mechanically | a raw colour, spacing or radius bypasses a token |
| **2 · axe-core** | every screen story | there is a single accessibility violation |
| **3 · contrast** | 64 enforced token pairs, both themes | a pair falls below the §3.9 floor |
| **4 · budgets** | the route bundles, gzip | the initial route exceeds its §6.4 budget |
| **5 · visual** | every screen, light and dark, pixel-diffed — plus 375 px reachability | anything changes that was not re-baselined on purpose |

---

## Status — measured, and what the measurement misses

**Eleven milestones are closed** (M0–M10), each with an exit test someone
other than its author can run and an exit report recording what was measured
**and what the measurement does not cover**. **M11** — the perimeter and
deployability — has landed in code and is still in progress: it has no exit
report, and nothing below claims otherwise.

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

Each report leads with what it could **not** establish, because that is the
part worth reading:

<details>
<summary><b>What each milestone could not establish</b> — expand</summary>

- **M1** passes three of five sub-tests unconditionally and two with a limit
  stated in full: the review queue is empty because no signal in this corpus
  reaches the 0.55–0.90 band, and 150,000 rows need 625.7 MB against the free
  tier's 500 MB.
- **M2**'s headline result is that the expensive half of the waterfall cannot
  pay for itself on this population — 87 of 100 domains sit behind a provider
  that answers identically for a real mailbox and an invented one. No `RCPT TO`
  was performed; port 25 is blocked where this was built.
- **M3**'s gate is **unrun, not passed.** "Recall@20 ≥ 0.80 on E1" needs human
  relevance judgements and E1 does not exist. What could be measured was: the
  cross-encoder returns R@1 +0.066 [+0.044, +0.088] over fusion, MMR costs
  nothing measurable at k=8, and the 150 ms rerank budget was missed by 13.7×.
- **M4** passes four criteria and fails one honestly: "revoke verified at
  Google" is verified against a stub, because nothing here has ever held a real
  OAuth grant.
- **M5**'s F1 passes under a stated bias: the labelled set was written by the
  extractor's author and now scores 1.000, so it has stopped discriminating.
- **M6**'s second clause is **unrun** — "calibrated against E2" needs 80 real
  cold emails collected with permission, and no such corpus is here. Two of the
  eight gates are also not deciding: G8 abstains with no independent perplexity
  scorer, and G6 runs an offline lexical entailer.
- **M7**'s first clause is **unrun**: nobody outside this repository has opened
  these screens. What did land is the other half — S2 virtualised and tested at
  220,347 rows, S4, the keymap registry, the palette, and **all five rules of
  the §6.6 design gate**.
- **M8** reports itself `"pass": false`. 20 messages left the outbox with 0
  duplicates and 0 uncertain rows, and a real Gmail DSN reaches the pattern
  table — but the sender is a `.invalid` domain that can never publish SPF.
  **Nothing in this repository has ever sent an email.**
- **M9** passes every clause, and the two things that would make it trustworthy
  are unrun. No mailbox has ever been polled — `REPLY_INBOX` defaults to
  reading `.eml` files from a directory — and the classifier has no accuracy
  figure, because ~200 labelled replies cannot exist until real mail arrives.
- **M11** has no report. What it did is in the [changelog](CHANGELOG.md) and
  checked by [`docs/24-deployment.md`](docs/24-deployment.md), whose first line
  is that the product **is deployable and has not been deployed**.

</details>

> [!IMPORTANT]
> **The honest summary:** the backend is close to done and the product is not.
> [`docs/23-release-readiness-gaps.md`](docs/23-release-readiness-gaps.md) is
> the list, by severity, and it audits the built artefact rather than the plan.

---

## Constraints this repository enforces

Not aspirations in a document; each is a test or a hook that fails the build.

- **No keys in the repository, ever.** `.env.example` documents the shape of
  the environment, and a test fails the build if any key in it carries a value.
  Keys reach the process through the environment only.
- **No emails to real founders.** `assertSendable()` denies by default against
  an allowlist, and `SEND_ENABLED` stays `false` until a person decides
  otherwise. `/health` reports which way it is set.
- **No scraping against terms of service.** No LinkedIn and no Wellfound.
  `www.data.gov.in/robots.txt` is `Disallow: /` for every agent, so the portal
  is never crawled — [ADR-0003](docs/adr/0003-registry-access-and-the-eligibility-proxy.md)
  records what each Indian registry serves and which door is the legal one.
  Politeness is code, not policy: RFC 9309 longest-match robots,
  `Content-Signal`, a per-host token bucket, conditional GET, `Retry-After`.
- **No mailbox is stored from the MCA register.** Only non-freemail domains
  survive ingestion; the committed fixture was redacted at collection and no
  evidence span quotes an address.
- **The fact ledger is append-only.** `fact_id` is
  `sha256(predicate|subject|object|source_url)` and nothing is ever updated
  except `retracted_at`. A merge in entity resolution is an assertion resolved
  at read time, not an edit — no fact is re-pointed, which keeps `fact_id`
  stable and makes a split free.
- **A recipient can always leave.** RFC 8058 one-click unsubscribe, and that
  one route alone requires no `Idempotency-Key`, because a header requirement
  that turned an unsubscribe into a `428` would be a dark pattern wearing a
  compliance badge.
- **Erasure is real.** DPDP erasure writes a tombstone, so a deleted person is
  refused on re-ingestion rather than quietly re-landed.
- **The interface never promises what it cannot do.** An undo is offered only
  where one can be performed (`web/tests/resilience.test.tsx`); a refusal that
  names the next step renders as that step, and a real fault keeps its trace id.

---

## Repository layout

| Tree | Holds | Specified by |
| --- | --- | --- |
| [api/](api/) | the control plane (`POST /tick`), the 38-table schema of record, 12 migrations, four ingest adapters, the fact ledger, entity resolution, generation and its gate stack, the send path, the reply loop · ~37,800 lines across 68 test modules | §7, §11.13, Appendix B |
| [web/](web/) | the React client — S0, S1, S2, S4, S5, S8, the keymap registry, the palette — and the five-rule CI design gate · 105 tests | §6, §6.6 |
| [docs/](docs/) | the design language, screens, components, flow and voice, art direction, the gap register, deployment | §6 |
| [docs/adr/](docs/adr/) | five decision records, each closing a numbered gap | Appendix F |
| [eval/](eval/) | the retrieval and gate harnesses, and the committed results | §8 |
| [ops/](ops/) | backup, manifest, restore drill, pruner, the soak harness | §9.9, §10.2 |
| [.github/workflows/](.github/workflows/) | `ci.yml`, `tick.yml`, `backup.yml` | §6.6, §7.2, §9.9 |

---

## Tech stack

| Layer | Choice | Why this and not the obvious alternative |
|---|---|---|
| API | **Python 3.12 · FastAPI · SQLAlchemy · Alembic** | forward-only migrations frozen by hash, so a shipped schema cannot drift |
| Database | **PostgreSQL 16 · pgvector · ltree · pg_trgm** | lexical, vector and taxonomy search in one transactional store — no second index to fall out of sync |
| Work queue | **`work_item` + `FOR UPDATE SKIP LOCKED`** | a queue that is a table: every stage's output outlives the process that wrote it |
| Security | **row-level security · magic links · CSRF double submit** | isolation enforced by the database, asserted against a second user |
| Client | **React 19 · TanStack Router, Query, Virtual · cmdk** | typed routes with filter state in the URL; a list virtualised to 220k rows |
| Design system | **CSS custom-property tokens · stylelint · axe-core · Playwright** | the design rules are a build step, not a review comment |
| Operations | **Docker Compose · GitHub Actions cron** | a scheduled `POST /tick` instead of an always-on worker, so it fits a free tier |

---

## A note on the name

The product is **InReach**. It was called *Margin* until the rename, and the
Python package, the databases and `margin-web` deliberately still say `margin`:
`MANIFEST.sha256` and `appendix_b.lock.json` pin shipped migrations and the
reflected schema under a forward-only rule, so a cosmetic rename cannot pay for
itself. A product name and an import path are allowed to differ;
[docs/18](docs/18-flow-and-voice.md) records the decision.

## Licence

[MIT](LICENSE), which is the licence every dependency in
[§4 of BLUEPRINT.md](BLUEPRINT.md) already carries, so there is nothing to
reconcile. Two things it does not cover, neither of them bundled here: the
three typefaces ([§3.2](BLUEPRINT.md)) are OFL 1.1 and are referenced rather
than committed, and the reference material described below is not ours to
license.

## Not in this repository

Saved copies of the reference tool's pages, the 11 MB YC fetch cache under
`eval/_cache/`, and the assignment brief. The first is someone else's content
to redistribute, the second is re-fetchable and overridable with `E0_CACHE`,
and the third is not ours to publish. The analysis that used all three is
committed; see [.gitignore](.gitignore) for the reasoning in place.
