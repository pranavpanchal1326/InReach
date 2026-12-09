# InReach

**A cold-outreach system that can prove every sentence it writes.**

Outreach to Indian startup founders, where the ask is a job and the recipient
owes you nothing. Every claim in a generated draft is bound to a stored fact,
every fact to a source URL and an evidence span, and anything that cannot be
bound does not get written.

The construction document is **[BLUEPRINT.md](BLUEPRINT.md)** — the data that
enters the system, the retrieval that ranks it, the generation that writes from
it, the gates that refuse to send it, the interface a person reviews it in, and
the operations that keep all of it inside a free tier. **[PLAN.md](PLAN.md)** is
the engineering plan and the index to everything else.

## Why not rank on who you know

The reference tool for this problem, Mapped, ranks on *biographical
coincidence* — its demo's `Connection` column reads "Men's Lacrosse". That
works for investment-banking recruiting, where the ask is a coffee chat and the
currency is tribal affiliation. It does not transfer to Indian startups, where
the ask is a job and the recipient has no alumni obligation to the sender.

So this ranks on **warrant** instead: a reason the message is worth the
founder's time, traceable to something the company actually did. [§1 of
PLAN.md](PLAN.md) argues the case; this is not a clone.

## Status

Ten milestones are closed, each with an exit report that records what was
measured **and what the measurement does not cover**. M11 — hardening and
deployability — is in progress and has no exit report yet, so nothing below
claims it.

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

Each report leads with what it could not establish, because that is the part
worth reading:

- **M1** passes three of five sub-tests unconditionally and two with a limit
  stated in full: the review queue is empty because no signal in this corpus
  reaches the 0.55–0.90 band, and 150,000 rows need 625.7 MB against the free
  tier's 500 MB.
- **M2**'s headline result is that the expensive half of the waterfall cannot
  pay for itself on this population — 87 of 100 domains are behind a provider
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
  cold emails collected with permission, and no such corpus is here. Two of
  the eight gates are also not deciding: G8 abstains with no independent
  perplexity scorer, and G6 runs an offline lexical entailer.
- **M7**'s first clause is **unrun**: nobody outside this repository has opened
  these screens. What did land is the other half — S2 virtualised and tested at
  220,347 rows, S4, the keymap registry, the palette, and **all five rules of
  the §6.6 design gate**, three of which had been blocked on this milestone
  since M0 and each of which carried a tripwire that fired.
- **M8** reports itself `"pass": false`. 20 messages left the outbox with 0
  duplicates and 0 uncertain rows, and a real Gmail DSN reaches the pattern
  table — but the sender is a `.invalid` domain that can never publish SPF, and
  "one-click unsubscribe works from a real client" is observable only from a
  real mailbox. **Nothing in this repository has ever sent an email.**

- **M9** passes every clause of its exit test, and the two things that would
  make it trustworthy are unrun. The loop ingests a reply, classifies it,
  chains a referral into a draft that §7.9's Don't-Send gate accepts, and
  counts an out-of-office in **none** of the four places a reply is counted.
  But no mailbox has ever been polled — `REPLY_INBOX` defaults to reading
  `.eml` files from a directory — and the classifier has no accuracy figure,
  because G23's ~200 labelled replies cannot exist until real mail arrives.
  M9 builds the mechanism that collects them and claims no number.

**M10 — Operate** is next. [§10.2 of BLUEPRINT.md](BLUEPRINT.md) lists all
eleven milestones in dependency order; each has an exit test someone other than
its author can run.

## Layout

| Tree | Holds | Specified by |
| --- | --- | --- |
| [api/](api/) | the control plane (`POST /tick`), the 36-table schema of record, Alembic, four ingest adapters, the fact ledger, entity resolution, generation and its gate stack, the send path, the reply loop, 1,238 tests | §7, §11.13, Appendix B |
| [docs/](docs/) | the design language, screens, components, flow and voice, art direction | §6 |
| [docs/adr/](docs/adr/) | four decision records, each closing a numbered gap | Appendix F |
| [eval/](eval/) | the retrieval and gate harnesses, and the committed results | §8 |
| [ops/](ops/) | backup, manifest, restore drill, pruner, the soak harness | §9.9, §10.2 |
| [web/](web/) | the React client — S2, S4, S5, the keymap registry, the palette — and the five-rule CI design gate, 58 tests | §6, §6.6 |
| [.github/workflows/](.github/workflows/) | `tick.yml`, `backup.yml`, `ci.yml` | §7.2, §9.9, §6.6 |

One architectural rule holds the whole thing together ([§7.1](BLUEPRINT.md)):
**nothing calls the next stage directly.** Every stage writes rows to
`work_item` and a worker claims them under `FOR UPDATE SKIP LOCKED`, which is
why a single scheduled `POST /tick` is the only entry point and why a tick
returns inside its budget whether or not the queue is empty.

## Running it

Postgres 16 with `pgvector`, `ltree` and `pg_trgm`; Python 3.12.

```bash
cd api
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
export DATABASE_URL=...       # no default; see api/README.md
export TICK_TOKEN=...
.venv/bin/python -m alembic upgrade head
.venv/bin/python -m pytest
```

The web client is separate and needs no database:

```bash
cd web
npm ci
npm run dev                   # the app, against a running api on :8000
node scripts/gate.mjs         # all five rules of §6.6
```

`margin/config.py` has **no default** for `DATABASE_URL` or `TICK_TOKEN`: the
process refuses to start rather than run against a guess. The test suite needs
a real Postgres — there are no mocks of the database, because most of what is
being tested is a constraint the database enforces.

Four CI gates run on every change, and only together do they mean anything:

```
1065 passed                                                   (pytest)
No new upgrade operations detected.                           (alembic check)
ok  Appendix B and appendix_b.lock.json match
    `alembic upgrade head` (36 tables)                        (schema_summary)
ok  9 migration(s) unchanged since they were frozen           (freeze_migrations)
PASS  5 of 5 rules enforced; 1 extra check beyond §6.6        (gate.mjs)
```

## Constraints this repository actually enforces

These are not aspirations in a document; each one is a test or a hook that
fails the build.

- **No keys in the repository, ever.** `.env.example` documents the shape of
  the environment and holds no value that is secret anywhere. Keys reach the
  process through the environment only.
- **No emails to real founders.** `assertSendable()` denies by default against
  an allowlist, and `SEND_ENABLED` stays `false` until a person decides
  otherwise. `/health` reports which way it is set.
- **No scraping against terms of service.** No LinkedIn and no Wellfound.
  `www.data.gov.in/robots.txt` is `Disallow: /` for every agent, so the portal
  is never crawled — [ADR-0003](docs/adr/0003-registry-access-and-the-eligibility-proxy.md)
  records what each Indian registry actually serves and which door is the legal
  one. Politeness is code, not policy: RFC 9309 longest-match robots,
  `Content-Signal`, a per-host token bucket, conditional GET, `Retry-After`.
- **No mailbox is stored from the MCA register.** Only non-freemail domains
  survive ingestion; the committed fixture was redacted at collection and no
  evidence span quotes an address.
- **The fact ledger is append-only.** `fact_id` is
  `sha256(predicate|subject|object|source_url)` and nothing is ever updated
  except `retracted_at`. A merge in entity resolution is an assertion resolved
  at read time, not an edit — no fact is re-pointed, which keeps `fact_id`
  stable and makes a split free.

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
