# Outreach engine for Indian startups — engineering plan

Reference tool: Mapped (mpped.com). This is **not** a clone; §1 explains why a clone
would fail on this problem.

## Thesis

Mapped ranks on **biographical coincidence** — its demo's `Connection` column literally
reads *"Men's Lacrosse"*. That works for investment-banking recruiting, where the ask is
a coffee chat and the currency is tribal affiliation.

It does not transfer to Indian startups, where the ask is a job and the recipient has no
time. So this system ranks on three axes where Mapped has one:

| Axis | Question | Mapped |
| --- | --- | --- |
| Capability fit | Can this person use what you can do? | absent |
| Warrant | Why you specifically, not a stranger? | their entire product |
| Receptivity | Is this person reachable *this week*? | absent |

**The product is a warrant-discovery and timing engine. The email is an output format,
not the product.**

Two load-bearing design commitments that shape every document below:

1. **Nothing is said that is not cited.** Every sentence in every draft binds to a fact
   with a source URL, and an NLI gate verifies the sentence actually follows from the
   fact it cites. Genericness and hallucination are the same failure, and this is the one
   mechanism that kills both.
2. **The score's job is to write the email's first line.** If a ranking feature cannot
   produce a sentence a human would say out loud, it does not belong in the model.
   Ranking and messaging are one artifact.

## Documents

| # | Doc | Covers |
| --- | --- | --- |
| 00 | [Open gaps](docs/00-open-gaps.md) | what is still unfinished or wrong, kept live |
| 01 | [Product thesis](docs/01-product-thesis.md) | the reframe, differentiation, scope, non-goals |
| 02 | [Architecture](docs/02-architecture.md) | components, dataflow, job DAG, sync/async boundary, degradation |
| 03 | [Data model](docs/03-data-model.md) | schema, entity resolution, provenance, bitemporality |
| 04 | [Ingestion](docs/04-ingestion.md) | sources, raw-first pipeline, politeness, idempotency, drift |
| 05 | [Matching & ranking](docs/05-matching-ranking.md) | two-stage retrieval, features, fusion, cold start |
| 06 | [Email engine](docs/06-email-engine.md) | evidence selection, generation, the seven gates |
| 07 | [Sending & replies](docs/07-sending-replies.md) | outbox, state machine, quotas, bounces, reply graph |
| 08 | [LLM engineering](docs/08-llm-engineering.md) | prompts as code, constrained decoding, injection defense |
| 09 | [Evaluation](docs/09-evaluation.md) | eval sets, metrics, CI gates, the human-email calibration test |
| 10 | [Observability & ops](docs/10-observability-ops.md) | logging, metrics, data quality, admin surface, runbooks |
| 11 | [Security & compliance](docs/11-security-compliance.md) | secrets, DPDP Act, PII, audit, the send guard |
| 12 | [Costs & scale](docs/12-costs-scale.md) | unit economics, free-tier limits, what breaks when |
| 13 | [Testing](docs/13-testing.md) | strategy, fixtures, fake SMTP, property tests |
| 14 | [Roadmap](docs/14-roadmap.md) | build order, definition of done, cut list, open decisions |
| 15 | [Design language](docs/15-design-language.md) | type, colour, grid, motion, the anti-slop ban list |
| 16 | [Screens & interactions](docs/16-screens.md) | five screens, signature interactions, admin surfaces |
| 17 | [Tokens & components](docs/17-components.md) | CSS tokens, eleven component specs, state matrix, responsive |
| 18 | [Flow, keyboard & voice](docs/18-flow-and-voice.md) | the review loop, keymap, interface copy, naming |
| 19 | [Art direction](docs/19-art-direction.md) | the copy-desk identity — supersedes 15's metaphor and colour |
| 20 | [The field](docs/20-the-field.md) | superseded — kept for the WebGL notes, now S7 only |
| 21 | [Founder emails](docs/21-founder-emails.md) | discovery beyond listing pages, pattern inference, measured cost per 1,000 |
| 22 | [Product completeness audit](docs/22-product-completeness-audit.md) | the 20 gaps between the blueprint and a product, with the schema and routes that close them |

**[BLUEPRINT.md](BLUEPRINT.md) supersedes docs 03 and 15–20, and restates the backend.**
It is the construction document: the measured reference study, the token system,
the component library, the screens, the frontend architecture, the backend 10×,
the evaluation harness, operations, and the build order. Start there.

### Decisions on the record

An ADR exists where a choice would otherwise be re-litigated every time
somebody new reads the schema. Appendix F tracks the gaps; these four are closed.

| ADR | Decision |
| --- | --- |
| [0001](docs/adr/0001-sector-taxonomy.md) | A hand-built 3-level `ltree` sector tree, not NIC 2008 — closes Appendix F G3, which blocked M0 |
| [0002](docs/adr/0002-schedule-outside-the-compute.md) | The schedule lives in GitHub Actions, not in the compute — closes G1 |
| [0003](docs/adr/0003-registry-access-and-the-eligibility-proxy.md) | What the Indian registries actually serve, measured endpoint by endpoint — the portal is `Disallow: /` and is never crawled, MCA is a 10-row-per-page stream rather than a bulk file, DPIIT is an operator file, and turnover is absent rather than approximated. Closes G26 |
| [0004](docs/adr/0004-careers-page-extraction-is-demand-driven.md) | Careers-page extraction runs behind M2's ranking, for the companies it surfaces, not ahead of it across the corpus. Closes G4 |

### Code

Everything above is a document. These are the trees M0 built, and
BLUEPRINT.md's section numbers are the specification each one answers to.

| Tree | Holds | Specified by |
| --- | --- | --- |
| [api/](api/) | the control plane (`POST /tick`), the 36-table schema of record, Alembic, four ingest adapters, the fact ledger, entity resolution and its review queue, hybrid retrieval, the account layer and its RLS boundary, résumé extraction and the three ranking axes, evidence selection and the gate stack, 900 tests | §7, §11.13, Appendix B |
| [eval/](eval/) | E0 known-item retrieval, E0b rerank, E2 gate calibration, E2b perplexity, E3 the 40-draft golden set, E5 résumé extraction | §8 |
| [ops/](ops/) | backup, manifest, restore drill, pruner, the soak harness | §9.9, §10.2 |
| [web/scripts/](web/scripts/) | the CI design gate, the contrast measurement, the Appendix A parity check | §6.6 |
| [.github/workflows/](.github/workflows/) | `tick.yml`, `backup.yml`, `ci.yml` | §7.2, §9.9, §6.6 |

Milestone exit reports record what was measured and what the measurement does
not cover: **[M0 — Foundations](docs/milestones/m0-exit-report.md)**,
**[M1 — Data](docs/milestones/m1-exit-report.md)**,
**[M2 — Founder emails](docs/milestones/m2-exit-report.md)**,
**[M3 — Retrieval](docs/milestones/m3-exit-report.md)**,
**[M4 — Account layer](docs/milestones/m4-exit-report.md)**,
**[M5 — Profile intake](docs/milestones/m5-exit-report.md)**,
**[M6 — Generation](docs/milestones/m6-exit-report.md)**. Four of the seven
report a criterion they could not meet or could only meet weakly: M3's recall
gate is unrun because E1 does not exist, M4's "revoke verified at Google" is
verified against a stub, M5's field-level F1 is measured on a labelled set the
extractor's own author wrote — which now scores 1.000 and has therefore stopped
discriminating — and M6's "G1–G8 calibrated against E2 to stack FP ≤ 0.20" is
unrun for the same reason as M3's: the corpus it names is 80 real cold emails
and none are here. M6's golden-draft criterion passes, with two of §7.9's eight
gates not running, G8 among them.

## Design thesis

The user is job-hunting and about to send something **in their own name** to a stranger who
might become their boss, forty times over. What they fear is not slowness — it is
embarrassment. So the interface's job is not throughput, it is **standing**: the user must
be able to defend every sentence if the founder replies *"how do you know that?"*

Provenance is therefore not a transparency feature. It is preparation for a conversation.
Three mechanisms carry it, each earned by the architecture rather than decorated on:

- **the evidence rail** — ambient citation beside the draft, not a tooltip you must be
  suspicious enough to hover
- **sentence-level accept / cut / regenerate** — borrowed from code review, because the
  draft is already sentences bound to facts, and the user wants to *approve*, not rewrite
- **the redaction test** — strike out everything person-specific; what is left is what
  would have been sent to anyone. Gate 6 shown visually instead of as a number

And one loop decision that matters more than any screen: **work is bounded and visibly
ends.** The user picks a batch of ten, reviews, and reaches *"Queue clear"* with
`Done for today` as a real button. Job-hunting is unbounded and demoralising; a session
someone completes beats a backlog they abandon.

**Identity: a copy desk.** Strip the software away and the work is — compile a file on a
company from public sources, extract what is usable, write one short letter; then mark it
up, query an unsupported claim, pass it for sending. Two mature visual languages fit those
halves exactly, and neither has been used in a SaaS interface: **the source file**
(classification bands, stamps, redaction, index tabs) and **proofreader's marks** (margin
marks keyed to text). Ground is manila, content is paper, and the accent is the **editor's
red pen** — annotation, not error, so failure signals by stamp, word and weight instead of
hue. Type is one variable superfamily, Archivo + Faustina, where the width axis does real
work.

And the asymmetry worth showing: **220,000 companies in, sixty words out.**

Full detail in [20](docs/20-the-field.md) and [19](docs/19-art-direction.md), with
structure in [15](docs/15-design-language.md) through [18](docs/18-flow-and-voice.md).

## Hard constraints

- **No paid API keys. No keys in the repo, ever.** Enforced by a `gitleaks` pre-commit
  hook, not by discipline. Local Ollama is the default inference path.
- **No emails to real founders.** Enforced by `assert_sendable()` in the send path
  (`api/margin/deliver/guard.py`, built in M8) with a deny-by-default
  allowlist, plus a test that asserts it throws, and `SEND_ENABLED` defaulting
  false as a second, independent control. A control, not a policy.
- **No scraping against terms of service.** No LinkedIn, no Wellfound. Stated openly in
  the methodology doc rather than quietly avoided.
