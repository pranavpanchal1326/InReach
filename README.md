# InReach

**A cold-outreach system that can prove every sentence it writes.**

Outreach to Indian startup founders, where the ask is a job and the recipient
owes you nothing. Every claim in a generated draft is bound to a stored fact,
every fact to a source URL and an evidence span, and anything that cannot be
bound does not get written.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="web/visual/baselines/dark/s4-review-linux.png">
  <img alt="The draft review screen: a five-line letter with each claim underlined, the two facts it is bound to on the right, and nine checks with one failing." src="web/visual/baselines/light/s4-review-linux.png">
</picture>

> *The review screen. Every underlined span is bound to the evidence beside it;
> `2 of 3 facts used` and `1 considered, not used` are counted, not claimed.*
>
> **These screenshots are the files CI diffs.** Rule 5 of the design gate
> photographs each screen in both themes against
> [`web/visual/baselines/`](web/visual/baselines/) and fails the build on any
> difference — so a README image cannot quietly stop matching the product.

The construction document is **[BLUEPRINT.md](BLUEPRINT.md)** — the data that
enters the system, the retrieval that ranks it, the generation that writes from
it, the gates that refuse to send it, the interface a person reviews it in, and
the operations that keep all of it inside a free tier. **[PLAN.md](PLAN.md)** is
the engineering plan and the index to everything else.

---

## Why not rank on who you know

The reference tool for this problem, Mapped, ranks on *biographical
coincidence* — its demo's `Connection` column reads "Men's Lacrosse". That
works for investment-banking recruiting, where the ask is a coffee chat and the
currency is tribal affiliation. It does not transfer to Indian startups, where
the ask is a job and the recipient has no alumni obligation to the sender.

So this ranks on **warrant** instead: a reason the message is worth the
founder's time, traceable to something the company actually did. [§1 of
PLAN.md](PLAN.md) argues the case; this is not a clone.

---

## What happens to one founder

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

**The one rule that holds it together** ([§7.1](BLUEPRINT.md)): *nothing calls
the next stage directly.* Every stage writes rows to `work_item`; a worker
claims them under `FOR UPDATE SKIP LOCKED`. That is why a single scheduled
`POST /tick` is the only entry point, and why a tick returns inside its budget
whether the queue is empty or holds a hundred thousand rows.

```mermaid
flowchart LR
    CRON["GitHub Actions<br/>schedule"] -->|"POST /tick<br/>bearer token"| TICK["control plane"]
    TICK --> LEASE[("work_item<br/>FOR UPDATE SKIP LOCKED<br/>lease · attempts · budget")]
    LEASE --> H1["ingest · resolve"] & H2["embed · score"] & H3["generate · gate"] & H4["send · poll · reply"] & H5["retain · erase · alert"]
    H1 & H2 & H3 & H4 & H5 -->|"new rows"| LEASE
    TICK -->|"returns inside budget_ms, always"| CRON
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

> **Two of these do not decide by default.** `ENTAILMENT_PROVIDER=coverage`
> makes G6 a lexical overlap check rather than entailment, and
> `PERPLEXITY_PROVIDER` is empty, so G8 abstains.
> [`.env.example`](.env.example) lists all eight provider switches and what
> each becomes when it is turned on. This is the largest distance between this
> repository and the product the documentation describes, and it is stated
> here rather than discovered later.

---

## The screens

Six of the nine screens in [§5](BLUEPRINT.md) are built. Every image below is
a CI baseline, rendered in a pinned browser in both themes, with zero axe
violations and every enforced token pair meeting the contrast floor.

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
and one key per decision — `⏎` approve, `r` regenerate, `x` mark a line.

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

**Not built:** S3 (person/company provenance), S6 (draft forensics), S7 (the
field), and S5's full reply graph — `GET /threads`, `GET /thread/{id}` and
`GET /replies/graph` exist and are tested with no interface over them.
[`docs/23`](docs/23-release-readiness-gaps.md) tracks each one.

---

## Status

**Eleven milestones are closed** (M0–M11), each with an exit test someone other
than its author can run. Ten have an exit report recording what was measured
**and what the measurement does not cover**; M11 is committed without one, and
nothing below claims otherwise.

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
| **M11** | Perimeter & deploy | CORS for the credentialed case · rate limits · CSRF double submit · the lifetime cap · a lockfile and an image that boots · S0, S1 and S8 | *no exit report* |

Each report leads with what it could **not** establish, because that is the
part worth reading:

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

**The honest summary:** the backend is close to done and the product is not.
[`docs/23-release-readiness-gaps.md`](docs/23-release-readiness-gaps.md) is the
list, by severity, and it audits the built artefact rather than the plan.

---

## Layout

| Tree | Holds | Specified by |
| --- | --- | --- |
| [api/](api/) | the control plane (`POST /tick`), the 38-table schema of record, 12 migrations, four ingest adapters, the fact ledger, entity resolution, generation and its gate stack, the send path, the reply loop · ~37,800 lines across 68 test modules | §7, §11.13, Appendix B |
| [web/](web/) | the React client — S0, S1, S2, S4, S5, S8, the keymap registry, the palette — and the five-rule CI design gate · 96 tests | §6, §6.6 |
| [docs/](docs/) | the design language, screens, components, flow and voice, art direction, the gap register, deployment | §6 |
| [docs/adr/](docs/adr/) | four decision records, each closing a numbered gap | Appendix F |
| [eval/](eval/) | the retrieval and gate harnesses, and the committed results | §8 |
| [ops/](ops/) | backup, manifest, restore drill, pruner, the soak harness | §9.9, §10.2 |
| [.github/workflows/](.github/workflows/) | `ci.yml`, `tick.yml`, `backup.yml` | §6.6, §7.2, §9.9 |

---

## Running it

### The whole product, one command

```bash
cp .env.example .env     # fill TICK_TOKEN and POSTGRES_PASSWORD
docker compose up --build
```

API on `http://localhost:8000`, client on `http://localhost:5173`. Set
`API_PORT`, `WEB_PORT` or `DB_PORT` in `.env` if something else holds those —
`CORS_ORIGINS` and `VITE_API_BASE` are derived from them, so the seam between
the two halves cannot be left half-moved.

This is development and self-host. Two of its settings are wrong anywhere
reachable, and both are commented in the file: `AUTH_LINK_IN_RESPONSE=true`
returns the sign-in link in the response body, and `COOKIE_SECURE=false`,
which it must be, because a `Secure` cookie is not sent over plain HTTP.
`SEND_ENABLED` is absent, and so false — §0.4. A test forbids it from
appearing there.

[`docs/24-deployment.md`](docs/24-deployment.md) is the deployment document,
and `.env.example`'s second half is every setting a real host needs —
including the eight that decide whether this generates letters or fills in a
template.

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
npm test                      # 96 tests
node scripts/gate.mjs         # all five rules of §6.6
npx playwright test --update-snapshots    # after a deliberate visual change
```

---

## What CI enforces

Five jobs on every change, and only together do they mean anything:

```
All checks passed!                                            (ruff)
Success: no issues found in 99 source files                   (mypy)
1426 passed                                                   (pytest, with a database)
No new upgrade operations detected.                           (alembic check)
ok  Appendix B and appendix_b.lock.json match
    `alembic upgrade head` (38 tables)                        (schema_summary)
ok  12 migration(s) unchanged since they were frozen          (freeze_migrations)
96 passed                                                     (vitest)
PASS  5 of 5 rules enforced; 1 extra check beyond §6.6        (gate.mjs)
```

The design gate's five rules are stylelint's ban list, axe-core over every
screen story at zero violations, every token pair against the contrast floor,
the route bundle budgets, and the visual diff — plus a 375 px reachability
check asserting that nothing overflows and that every nav target meets
WCAG 2.2 SC 2.5.8.

---

## Constraints this repository actually enforces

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
