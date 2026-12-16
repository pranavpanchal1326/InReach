<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/hero-dark.svg">
  <img alt="InReach. A cold email that can prove every sentence it writes. Beside the title, a three-line letter to Aditi Rao, CTO and co-founder of Paylark, with two claims underlined and footnoted to the two facts they are bound to, each with its source and date, and a strip of eight gate checks with one failed." src="docs/assets/readme/hero-light.svg" width="100%">
</picture>

<br>

[![CI](https://github.com/pranavpanchal1326/InReach/actions/workflows/ci.yml/badge.svg)](https://github.com/pranavpanchal1326/InReach/actions/workflows/ci.yml)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-0f766e.svg)](LICENSE)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776ab.svg?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688.svg?logo=fastapi&logoColor=white)
![PostgreSQL 16 + pgvector](https://img.shields.io/badge/PostgreSQL_16-pgvector-4169e1.svg?logo=postgresql&logoColor=white)
![React 19](https://img.shields.io/badge/React-19-149eca.svg?logo=react&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-strict-3178c6.svg?logo=typescript&logoColor=white)
![SEND_ENABLED=false](https://img.shields.io/badge/SEND__ENABLED-false-b42318.svg)

**[Watch the film](https://youtu.be/6AQ8yC7zoJg)** ·
**[Quick start](#quick-start)** ·
**[How it works](#how-it-works)** ·
**[The screens](#the-screens)** ·
**[Status](#status--measured-and-what-the-measurement-misses)** ·
**[Blueprint](BLUEPRINT.md)** ·
**[Gap register](docs/23-release-readiness-gaps.md)** ·
**[Changelog](CHANGELOG.md)** ·
**[Contributing](CONTRIBUTING.md)**

<br>

<a href="https://youtu.be/6AQ8yC7zoJg">
  <picture>
    <source media="(prefers-reduced-motion: reduce) and (prefers-color-scheme: dark)" srcset="docs/assets/readme/film-dark.svg">
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/assets/readme/film-light.svg">
    <img alt="A 25-second cut of the InReach launch film, looping: a wall of identical cold emails; a line flagged 'no source'; a letter whose claims are underlined to their facts; the fact ledger row behind one claim; a founder ranked on fit, warrant and receptivity; the eight checks with one failing; the sent table with one letter marked uncertain; a reply's referral becoming a new draft; and the title card, Every sentence, proven. Click to watch the full 81-second film on YouTube." src="docs/assets/readme/film-trailer.webp" width="100%">
  </picture>
</a>

<sub>▶ <b><a href="https://youtu.be/6AQ8yC7zoJg">Watch the 81-second launch film</a></b>: one cold email, from a wall of identical ones to a letter where every line has a source.<br>
The loop above is 25 seconds of it, cut from <a href="site/public/film/"><code>site/public/film/</code></a>; with reduced motion on, you see a still poster instead.</sub>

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
  <img alt="At a glance: 11 milestones closed, 1,538 backend tests against a real Postgres, 128 client tests, 38 tables over 14 forward-only migrations, 8 generation gates, 7 of 9 screens built, 5 public sources, and 0 emails ever sent." src="docs/assets/readme/numbers-light.svg" width="100%">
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
- [Who is worth a letter](#who-is-worth-a-letter)
- [Finding a founder's address](#finding-a-founders-address)
- [A draft, then a letter](#a-draft-then-a-letter)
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
- [Contributing and security](#contributing-and-security)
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

    subgraph resolve["② Resolve — who is who, and how to reach them"]
        D{{"entity resolution<br/>er_decision + review queue"}}
        E[["founder email<br/>suppression → discovery → pattern → DNS/MX<br/>→ provider → catch-all → RCPT TO<br/>six statuses; sent only to confirmed or inferred"]]
        D --> E
    end
    C --> D

    subgraph rank["③ Rank — against you, not against a crowd"]
        R0["your résumé<br/>→ profile, versioned"]:::you
        R1["hybrid retrieval<br/>lexical + vector fusion"]
        R2["cross-encoder rerank"]
        R3["MMR — no two of a kind"]
        R0 --> R1 --> R2 --> R3
    end
    C --> R1
    R3 --> F["three tiers, equal axes<br/>strong match · worth a look · thin evidence"]

    subgraph gen["④ Generate — bound, then gated"]
        G1["compose from the chosen facts only"]
        G2{{"G1–G8 — structure · blocklist<br/>burstiness · specificity · fact currency<br/>entailment · swap test · perplexity"}}
        G1 --> G2
    end
    F --> G1
    G2 -->|"any gate rejects"| G3["regenerate, or hold<br/>never silently softened"]
    G3 --> G1

    G2 -->|"all pass"| H["draft, with its evidence<br/>and every check's number"]
    E --> H
    H --> I{{"⑤ A person reads it<br/>approve · hold · rewrite"}}:::you
    I -->|"approved, one commit"| J["send window · per-mailbox warmup<br/>lifetime cap · unsubscribe header"]
    I -.->|"Undo, while still queued"| H
    J --> K["outbox — exactly once,<br/>or recorded as uncertain"]
    K --> L["⑥ reply classified<br/>a referral chains into a new warranted draft"]
    L --> C

    classDef src fill:#15223B,stroke:#79ABFF,color:#EEF3FA
    classDef you fill:#1D63D6,stroke:#79ABFF,color:#FFFFFF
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

### Who is worth a letter

Ranking starts from **your** résumé, not from a crowd's taste. The query is the
skills and roles read from it, minus any marked *Unsure*, so a wrong reading is
fixed once, on the résumé screen, rather than argued with on every row. Each scoring sweep
pulls the 200 best companies from each of two arms, fuses them, and keeps 60 for
scoring ([`retrieval/search.py`](api/margin/retrieval/search.py),
[`handlers/scoring.py`](api/margin/handlers/scoring.py)). Then three axes of equal
weight decide the tier ([`rank.py`](api/margin/rank.py)).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/funnel-dark.svg">
  <img alt="Left, retrieval narrowing: 200 lexical and 200 dense candidates, fused to 100 by weighted reciprocal-rank fusion (k 60, lexical weight 0.1), a cross-encoder rerank that is off by default, MMR with lambda 0.7, and 60 companies out, each with its trace. Right, scoring for the fixture founder Aditi Rao at Paylark: fit 0.81 for the same Go and Postgres stack, warrant 0.74 for a seed raised three weeks ago, receptivity 0.69 for hiring a backend engineer, blended 0.75 at one third each, which lands in the strong-match band above 0.55. Thin evidence below 0.30, or with fewer than two reasons, or with no address." src="docs/assets/readme/funnel-light.svg" width="100%">
</picture>

The tiers are bands, not ranks, on purpose. Between two runs over the same
corpus, 95% of scores moved by 0.058 or less ([§8.4](BLUEPRINT.md)), so the
middle band is 0.25 wide, four times that: a founder's tier holds under the same
noise that makes a numeric rank meaningless. Nothing has yet measured what spread
these bands produce on a real corpus, and [`rank.py`](api/margin/rank.py) says
so. And *strong match* takes more than a score: fewer than two reasons, or no
address to write to, is thin evidence however high the number.

### Finding a founder's address

Nobody's mailbox is bought or scraped. An address is worked out, one rung at a
time, cheapest and least intrusive first. Only the last two rungs talk to a mail
server, and the last one stops at `RCPT TO`: nothing is ever sent
([`emails/waterfall.py`](api/margin/emails/waterfall.py),
[21 · Founder emails](docs/21-founder-emails.md)).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/waterfall-dark.svg">
  <img alt="A seven-rung ladder: 0 suppression, checked first, an opt-out outranks the ladder; 1 discovery from git commits, security.txt, Hacker News and MCA filings; 2 pattern generation ranked by the domain's history; 3 DNS and MX, where a domain with no MX ends; 4 provider, which decides whether an answer can mean anything; 5 catch-all probe with a nonsense address first; 6 RCPT TO for non-catch-all domains only, never DATA. Rungs 0 to 4 use no mail server; 5 and 6 talk to one. Right: confirmed and inferred may be sent to; guessed may be drafted but never sent, per ADR-0006; unverifiable, suppressed and bounced are neither. M2 measured 147 of 148 founders ending at guessed, and 87 of 100 domains on providers that answer every RCPT alike." src="docs/assets/readme/waterfall-light.svg" width="100%">
</picture>

M2's finding shaped the rule. On this population, the expensive end of the ladder
can't pay for itself: port 25 is closed on most networks, and most domains sit
behind providers that answer the same way for any address. So
[ADR-0006](docs/adr/0006-draft-to-a-guess-send-only-to-a-confirmation.md) splits
the decision in two. A letter may be **drafted** to a guess, and it is never
**sent** to one. The review screen says it is a guess before you approve, so you
never have to find out afterwards.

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
    You->>Web: upload or paste résumé (S1)
    Web->>API: POST /profile
    API->>DB: profile v1, the text discarded
    Tick->>API: claim score · generate · gate
    API->>DB: scored list, drafts with bindings and gate verdicts
    You->>Web: open Review (S4), read the evidence
    You->>Web: Approve & send
    Web->>API: POST /draft/{id}/approve (Idempotency-Key)
    API->>DB: draft → approved + outbox row, one commit
    API-->>Web: queued — toast with Undo
    opt Undo, only while the row is still queued
        Web->>API: withdraw
        API->>DB: outbox → withdrawn, draft → review
    end
    Tick->>API: claim send — window, warmup, lifetime cap
    API->>DB: sent, bounced, suppressed — or uncertain, for a person
    Tick->>API: poll replies
    API->>DB: reply classified — a referral becomes a new draft
```

### A draft, then a letter

Two state machines meet at one click. A draft can loop through its gates, be
refused, or be held; it can't reach the outbox without a person. Once approved, a
letter leaves **once**, or it waits as *uncertain* until a person says what
happened. It is never retried on a guess.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/lifecycle-dark.svg">
  <img alt="Draft lane: generating, gating (regenerate at most twice), review when all gates pass, rejected after two regenerations or by the Don't-Send gate on thin evidence, held on Hold or when a fact is withdrawn after the checks ran, approved on Approve and send, and sent. Approval is one commit that writes the outbox row. Outbox lane: queued, leased under SKIP LOCKED, back to queued when a lease expires or the send window closes, then sent, bounced, suppressed, failed, or uncertain, which is never retried and waits for a person to say It arrived or It did not. A queued letter can be taken back, to withdrawn; the draft returns to review, and approving again revives the same row." src="docs/assets/readme/lifecycle-light.svg" width="100%">
</picture>

The take-back is a race, settled by the database. Withdrawing is one
`UPDATE … WHERE state = 'queued'`, and the send handler's claim moves the same
row to `leased` under `FOR UPDATE SKIP LOCKED`. Exactly one of them wins, so the
Undo never pretends to recall a letter that may already have left
([`deliver/outbox.py`](api/margin/deliver/outbox.py), migration `0013`).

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

<details>
<summary><b>The tables underneath</b>: the 20 of 38 that one letter touches, and how they join (click to expand)</summary>
<br>

Every arrow in the pipeline is one of these rows. The full schema of record is
Appendix B of [BLUEPRINT.md](BLUEPRINT.md), pinned by `appendix_b.lock.json`,
and [03 · Data model](docs/03-data-model.md) explains it.

```mermaid
erDiagram
    source ||--o{ fact : "is cited by"
    entity ||--o{ fact : "is the subject of"
    entity ||--o| company : "resolves to"
    entity ||--o| person : "resolves to"
    entity ||--o{ er_decision : "is compared in"
    company ||--o{ affiliation : "employs"
    person ||--o{ affiliation : "holds"
    person ||--o{ email_candidate : "may be reached at"
    app_user ||--o{ profile : "versions"
    app_user ||--o{ candidate_score : "ranks"
    person ||--o{ candidate_score : "is scored as"
    app_user ||--o{ draft : "owns"
    person ||--o{ draft : "receives"
    profile ||--o{ draft : "is written from"
    draft ||--|{ draft_sentence : "is made of"
    draft_sentence ||--o{ draft_binding : "is bound by"
    fact ||--o{ draft_binding : "backs"
    draft ||--o{ gate_result : "is judged by"
    draft ||--o{ outbox : "is queued as"
    app_user ||--o{ mailbox : "connects"
    mailbox ||--o{ outbox : "sends"
    person ||--o{ thread : "corresponds in"
    thread ||--o{ outbox : "continues"
    thread ||--o{ message : "holds"
    app_user ||--o{ work_item : "has work in"

    fact {
        string fact_id PK "sha256 of predicate, subject, object, source"
        uuid subject_id FK
        text predicate
        jsonb object_json
        date valid_from
        uuid source_id FK
        text evidence_span
        string evidence_hash
        timestamptz retracted_at "the only column ever set"
    }
    draft_binding {
        uuid draft_id FK
        smallint ordinal FK
        string fact_id FK
        int span_start
        int span_end
    }
    outbox {
        uuid outbox_id PK
        uuid draft_id FK
        text recipient
        text state "queued, leased, sent, bounced, suppressed, uncertain, failed, withdrawn"
    }
```

</details>

---

## The screens

Seven of the nine screens in [§5](BLUEPRINT.md) are built. Every image in the
table below is a CI baseline. CI renders it in a pinned browser in both themes,
checks it has zero axe violations, and checks that every enforced colour-token
pair meets the contrast floor.

> [!NOTE]
> **These screenshots are the same files CI diffs.** Rule 5 of the design gate
> photographs every screen in both themes against
> [`web/visual/baselines/`](web/visual/baselines/) and fails the build on any
> difference, so an image here can't quietly drift from the product. Your
> GitHub theme decides whether you see the light or the dark render.

### S4 · Review: the letter, and why each line is there

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="web/visual/baselines/dark/s4-review-linux.png">
  <img alt="The draft review screen: a five-line letter to Aditi Rao with each claim underlined, the facts it cites on the right (2 of 3), and the checks — structure, phrases, rhythm, specificity, currency, entailment failed, swap test, machine tone skipped — with one fact withdrawn since it was checked, and an 'only for them' score of 42%." src="web/visual/baselines/light/s4-review-linux.png">
</picture>

<p align="center"><sub>
Every underlined span is bound to the evidence beside it.
<code>2 of 3 facts used</code> and <code>1 considered, not used</code> are counted, not claimed.
</sub></p>

The letter appears line by line, with the evidence beside it and every check's
result. Each decision is a button you can see: **Edit line**, **Rewrite line**,
**Rewrite letter**, **Hide the facts**, **Copy**, **Hold** and **Approve & send**.
The arrow keys move between lines; no decision hides behind a key. This screen
is set up so that you approve the letter only after reading what it rests on.

<table>
<tr>
<td width="50%" valign="top">

**S0 · Sign in.** There is no password. One field, one link, and the same link
creates an account: *"Nothing is sent to anyone until you approve it."* The link
opens your session and takes you straight to the next step: a new account lands
on the résumé screen, a returning one on the list.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="web/visual/baselines/dark/s0-signin-linux.png">
  <img alt="The sign-in screen: Sign in to InReach, one email field, a Get a sign-in link button, and a note that the same link creates an account and nothing is sent until you approve it." src="web/visual/baselines/light/s0-signin-linux.png">
</picture>

</td>
<td width="50%" valign="top">

**S0 · Your mailbox.** The connected mailbox shows its warm-up day and how many
sends are left today. **Connect Gmail** goes to Google; the permission is stored
encrypted on the server, and you can disconnect at any time.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="web/visual/baselines/dark/s0-connect-linux.png">
  <img alt="The mailbox screen: one connected Gmail address, up to 100 a day on warm-up day 21, 93 sends left today, a Disconnect button and a Connect Gmail button." src="web/visual/baselines/light/s0-connect-linux.png">
</picture>

</td>
</tr>
<tr>
<td width="50%" valign="top">

**S1 · Your résumé.** Drop in a PDF or Word file, or paste the words. The file
becomes text you can read and fix before anything is extracted. Two-column PDFs
come out one column at a time, links hidden behind words are recovered, and a
scan or a password-protected file is refused with the reason. Every field read out of it sits
next to **the quote it came from**, and low-confidence readings get their own
*Unsure* group, so you can fix a wrong reading instead of arguing with it.
Replacing the résumé ranks everyone again and says so first. Writing samples are
measured and then thrown away.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="web/visual/baselines/dark/s1-intake-linux.png">
  <img alt="The résumé screen: a note that the résumé was read on 1 March 2026 and that replacing it ranks everyone again, a drop zone for PDF or Word files, a text area to check or paste the résumé, and an optional writing-samples field whose samples are measured and thrown away." src="web/visual/baselines/light/s1-intake-linux.png">
</picture>

</td>
<td width="50%" valign="top">

**S2 · People.** Each row leads with **why**, not who: *"same Go and Postgres
stack · raised seed three weeks ago · hiring a backend engineer."* The
thin-evidence tier is folded away as *not enough to write about yet*. The list is
virtualised and tested at 220,347 rows.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="web/visual/baselines/dark/s2-list-linux.png">
  <img alt="The people list grouped into strong match, worth a look and thin evidence, each row leading with its warrant rather than a name, with an evidence strip and the address status." src="web/visual/baselines/light/s2-list-linux.png">
</picture>

</td>
</tr>
<tr>
<td width="50%" valign="top">

**S3 · A founder.** Why this person, on the same three axes the list ranks by.
Their roles on a timeline above yours, with the overlap named: *"You overlapped
at Paylark for 39 months."* And everything InReach knows about them, each fact
with its source. A retracted fact stays on the page, struck through, instead of
quietly disappearing.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="web/visual/baselines/dark/s3-profile-linux.png">
  <img alt="A founder's page: Aditi Rao, CTO and co-founder at Paylark, with a confirmed address; why this person on fit, something to write about and timing; a timeline of her roles above the sender's, noting 39 months of overlap; and four facts with their sources, one struck through as retracted and one marked no longer true." src="web/visual/baselines/light/s3-profile-linux.png">
</picture>

</td>
<td width="50%" valign="top">

**S4 · Review.** Drafts that passed their checks wait here, each with what it is
about and how many facts it cites. When there is nothing to review, it says so
and points you to the next thing to do.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="web/visual/baselines/dark/s4-queue-linux.png">
  <img alt="The review queue: Ready for you, two drafts — Aditi Rao at Paylark, the Razorpay migration, 4 facts cited; Karthik Menon at Switchyard, UPI autopay, 3 facts cited." src="web/visual/baselines/light/s4-queue-linux.png">
</picture>

</td>
</tr>
<tr>
<td width="50%" valign="top">

**S5 · Sent.** Replies first, each classified: *referred you on*, *unclear —
needs you*. There is no reply rate until 200 letters have gone, because a ratio
over so few isn't a number. Each letter is sent exactly once or marked **Not sure
it arrived**, and that one is never retried on its own: you say *It arrived* or
*It did not*. A letter still queued can be taken back.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="web/visual/baselines/dark/s5-outbox-linux.png">
  <img alt="The sent page: a banner saying InReach could not tell whether one letter arrived; replies, 2 to 12 letters, with a referral and one needing you; and the letters table with sent, bounced, not-sure-it-arrived and queued rows, It arrived and It did not buttons, and Take back on the queued one." src="web/visual/baselines/light/s5-outbox-linux.png">
</picture>

</td>
<td width="50%" valign="top">

**S8 · Settings.** A send window means nothing until you know whose nine
o'clock it is, so the timezone sits right beside it. The daily target is what a
new mailbox warms up *towards*, so it never sends more than is safe. And a
**never mention** list: a fact that mentions one is never used, and a draft that
says one anyway is refused.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="web/visual/baselines/dark/s8-settings-linux.png">
  <img alt="Settings: sending days, sending hours from 9 AM to 6 PM in Asia/Kolkata, a daily target of up to 100 letters, a signature, and a never-mention list." src="web/visual/baselines/light/s8-settings-linux.png">
</picture>

</td>
</tr>
</table>

### Beyond the baselines: search, redaction, undo, and the phone

These four come from the same screen stories (fixture data, no network) in a
real Chromium, in both themes. They are **not** CI baselines, because they show
interactions the visual diff doesn't capture. The one network call the approve
shot needs is answered in the browser with the API's own response shape.

<table>
<tr>
<td width="50%" valign="top">

**`⌘K` opens Search** from anywhere, as does the Search button in every
header. Find a person, or go to any page: People, Review, Sent, Résumé, Mailbox,
Settings. Beyond it, the keyboard only moves between lines on the review screen
and undoes a toast with `⌘Z`; every other action is a button you can see.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/palette-dark.png">
  <img alt="The Search palette open over the review screen: a field reading Search people, or go to a page, and six destinations under Go to." src="docs/assets/readme/palette-light.png">
</picture>

</td>
<td width="50%" valign="top">

**Hide the facts** is the redaction test. It blanks out every bound span. What
is left shows how much of the letter was written *only for this person*:
*"Redaction on. 32 of 56 words survive."*

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/redaction-dark.png">
  <img alt="The draft with its fact-bound spans blanked out, a Show the facts toggle, the panel reading With the facts hidden, 32 of 56 words are left, and a toast reading Redaction on, 32 of 56 words survive." src="docs/assets/readme/redaction-light.png">
</picture>

</td>
</tr>
<tr>
<td width="50%" valign="top">

**Approve & send, and Undo.** Approving writes the draft and its outbox row in
one commit, then says exactly what happens next. **Undo** withdraws the letter
while it is still queued, and the server refuses once a tick has claimed it.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/approve-dark.png">
  <img alt="The review screen after approval, with a toast reading Approved. Queued to send to aditi@paylark.example, and an Undo button." src="docs/assets/readme/approve-light.png">
</picture>

</td>
<td width="50%" valign="top">

<table>
<tr>
<td width="48%" valign="top">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/mobile-list-dark.png">
  <img alt="The people list at 375 pixels wide: an icon nav across the top, the filters, and each row's full reason above the name, role and evidence strip." src="docs/assets/readme/mobile-list-light.png">
</picture>

</td>
<td valign="top">

**At 375 px,** the sidebar turns into a row of icons and each candidate stacks
vertically: the full reason first, free to wrap, then name and role, then the
evidence strip. CI's reachability check runs at this width and asserts that
nothing overflows and that every nav target meets WCAG 2.2 SC 2.5.8.

</td>
</tr>
</table>

</td>
</tr>
</table>

**Not built yet:** S6 (draft forensics), S7 (the field), and S5's full reply
graph. S5 lists replies from `GET /threads`; `GET /thread/{id}` and
`GET /replies/graph` exist and are tested, but no screen uses them yet.
[`docs/23`](docs/23-release-readiness-gaps.md) tracks each one.

---

## Quick start

**You need** Docker with Compose v2, and nothing else. The database, the
migrations, the API, the client and a local scheduler all run in containers.

```bash
cp .env.example .env     # fill in TICK_TOKEN and POSTGRES_PASSWORD
docker compose up --build
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/stack-dark.svg">
  <img alt="What docker compose up starts, in dependency order: db (Postgres 16 with pgvector, ltree and pg_trgm, port 55433); once healthy, migrate runs alembic upgrade head over 14 forward-only migrations and exits; then seed loads 131 YC companies in India and their 251 founders and exits, and api (FastAPI, the control plane, GET /health shows every switch, port 8000) starts. ticker calls POST /tick every 60 seconds with a 20-second budget. web (the React client, Vite with live reload, port 5173) fetches from api; site (the public site, port 4321) links into web. An optional --profile local-model adds ollama with qwen2.5:7b-instruct, about 4.7 GB." src="docs/assets/readme/stack-light.svg" width="100%">
</picture>

| Service | URL | What it is |
|---|---|---|
| `site` | http://localhost:4321 | the public site; "Sign in" and "Get started" open the client |
| `web` | http://localhost:5173 | the React client (Vite dev server, live reload) |
| `api` | http://localhost:8000 | the API; `GET /health` shows how every switch below is set |
| `db` | `localhost:55433` | Postgres 16 with `pgvector`, `ltree`, `pg_trgm` |
| `ticker` | — | calls `POST /tick` every minute; the local stand-in for `tick.yml` |
| `migrate` | — | runs `alembic upgrade head` once, then exits |
| `seed` | — | loads the committed sample in `data/seed/` — 131 Indian YC startups and their 251 current founders — then exits; a second `up` finds it loaded and does nothing |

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

The letters in the CHANGELOG were written by `llama3.1:8b` from an Ollama
already running on the machine. On an 8 GB GPU, keep `OLLAMA_NUM_CTX` at its
default of 4096: the model's own default asks for more memory than the card
has. To point the API at that Ollama instead of the profile's, in `.env`:

```bash
OLLAMA_URL=http://host.docker.internal:11434/api/chat
OLLAMA_MODEL=llama3.1:8b
```

G8, the perplexity gate, abstains until it has its scorer. Download GPT-2
small (about 550 MB, checked against pinned SHA-256 digests) and switch it on:

```bash
cd api && python -m margin.generate.gpt2 fetch ../.models/gpt2
# then, in .env:
PERPLEXITY_PROVIDER=gpt2
```

Compose mounts `.models/gpt2` into the API read-only. With the switch on and
the folder empty, letter writing fails loudly rather than pass G8 unmeasured.

> [!TIP]
> **Ports already taken?** Set `API_PORT`, `WEB_PORT`, `SITE_PORT` or `DB_PORT`
> in `.env`, or on the command line: `API_PORT=8010 WEB_PORT=5180 docker compose up`.
> `CORS_ORIGINS`, `VITE_API_BASE` and the links between the site and the client
> are worked out from those values, so nothing can end up pointing at the wrong port.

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
npm test                    # 128 tests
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
check is a constraint the database itself enforces. The suite runs in its own
`<name>_test` database, which it drops and recreates on every run, so it never
touches your development data.

> [!NOTE]
> **Without `DATABASE_URL`, the suite refuses to run** rather than skipping its
> database tests and exiting 0, which it used to do. `pytest -m no_db` runs the
> part that needs no database: the manifests and the contract checks. The trap
> and its fix are recorded in
> [`docs/23`](docs/23-release-readiness-gaps.md) P1.1.

<details>
<summary><b>Regenerating the diagrams in this README</b></summary>
<br>

The twelve animated diagrams in this file, and the film poster, come from one
script with no dependencies. It reads its colours, typefaces and easing from the
shipped tokens in [`web/src/tokens/tokens.css`](web/src/tokens/tokens.css), so
each diagram sits on the same sky as the CI screenshots beside it, in both
themes:

```bash
python docs/assets/readme/make_diagrams.py
```

The motion is CSS inside each SVG, so it plays where GitHub shows the image and
needs no script. Every element is drawn in its finished place and animated
*from* somewhere else, so a reader with reduced motion turned on sees the
complete diagram, still. The film loop
([`film-trailer.webp`](docs/assets/readme/film-trailer.webp)) is cut from
`site/public/film/inreach-film.mp4` with `ffmpeg`, and the `<picture>` around it
serves the still poster under `prefers-reduced-motion`.

</details>

---

## What CI enforces

Every change runs all of these. They mean something only together:

```text
All checks passed!                                            (ruff)
Success: no issues found in 102 source files                  (mypy)
1538 passed, 1 skipped                                        (pytest, with a database)
No new upgrade operations detected.                           (alembic check)
ok  Appendix B and appendix_b.lock.json match
    `alembic upgrade head` (38 tables)                        (schema_summary)
ok  14 migration(s) unchanged since they were frozen          (freeze_migrations)
128 passed                                                    (vitest)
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
| **3 · contrast** | 66 enforced token pairs, in both themes | any pair falls below the §3.9 floor |
| **4 · budgets** | the gzipped route bundles | the initial route goes over its §6.4 budget |
| **5 · visual** | every screen in light and dark, pixel-diffed, plus a reachability check at 375 px | anything changes that wasn't deliberately re-baselined |

Beside them, `ci.yml` runs the design gate inside Playwright's own image, pinned
to the exact version `web/package.json` depends on, so the Linux baselines are
always rendered by the same Chromium. It also runs a compressed soak: 216 ticks,
the full 72-hour sequence, against a live Postgres, with overlapping ticks and
injected faults, each held to its 20-second budget
([`ops/soak.py`](ops/soak.py)). `site.yml` builds the public site on every change
to it, and checks that the film and every legal page are in the build.

---

## Status — measured, and what the measurement misses

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/milestones-dark.svg">
  <img alt="A timeline of milestones M0 to M11. M0, M5 and M9 pass. M1, M2, M4 and M10 pass with a limit stated. M3, M6 and M7 have a clause unrun, not passed. M8 reports pass false. M11 passes with a limit stated." src="docs/assets/readme/milestones-light.svg" width="100%">
</picture>

**Twelve milestones are closed** (M0 to M11). Each has an exit test that someone
other than its author can run, and an exit report that records what was measured
**and what the measurement leaves out**. Closing M11, the security perimeter and
the image, did not deploy anything: the product is deployable and **has not been
deployed**.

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
| **M11** | Perimeter & deploy | CORS for the credentialed case · rate limits · CSRF double submit · the lifetime cap · a lockfile and an image that boots · S0, S1 and S8 | **[report](docs/milestones/m11-exit-report.md)** |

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
  cold emails collected with permission, and there is no such corpus here. G6
  runs an offline word-overlap check instead of NLI. G8 abstains in a default
  checkout; with `PERPLEXITY_PROVIDER=gpt2` it now runs §8.11's scorer, but its
  floor was measured on YC prose, not on cold letters, so it is probably loose.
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
- **M11** passes all six clauses against an image built from the commit under
  test, and its first run found that the image did not install what the lock
  said: pip filled a gap in the lock with an unpinned package. That is fixed,
  and a test keeps it fixed. What it cannot establish is a deployment: no TLS,
  no proxy, no `COOKIE_SECURE=true`, no mailer for sign-in links has ever been
  run. And the lifetime cap's check on live data covers nobody, because
  nothing has been sent.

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

**No letter to a guessed address.** A `guessed` address may be drafted to, so
you can see the letter, and is never sent to. Only `confirmed` and `inferred`
are sendable ([ADR-0006](docs/adr/0006-draft-to-a-guess-send-only-to-a-confirmation.md)).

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
it can actually be done (`web/tests/resilience.test.tsx`). Approving offers it
only while the letter is still queued, and the server refuses once a tick has
claimed it. A refusal that names the next step is shown as that step, and a real
fault keeps its trace id.

</td>
</tr>
</table>

---

## Repository layout

```text
InReach/
├── api/                  the control plane, the schema of record, and every stage of the pipeline
│   ├── margin/           ingest · facts · er · emails · retrieval · profile · generate · deliver · replies · ops
│   ├── migrations/       14 forward-only migrations, frozen by hash
│   └── tests/            75 test modules, run against a real Postgres
├── web/                  the React client and the five-rule design gate
│   ├── src/screens/      s0-connect · s1-intake · s2-list · s3-profile · s4-review · s5-outbox · s8-settings
│   └── visual/baselines/ the screenshots CI diffs, and this README shows
├── site/                 the public site: home, sign-in, early access, the legal pages, the launch film
├── data/seed/            the committed sample: 131 Indian YC startups and their 251 founders
├── docs/                 25 numbered design documents, ADRs, milestone reports, legal
├── eval/                 the retrieval and gate harnesses, with committed results
├── ops/                  backup, manifest, restore drill, pruner, the soak harness
├── prototype/            the static draft-review prototype, still linted with the client
├── preview/              contact sheets of the pages and the app
└── .github/workflows/    ci.yml · site.yml · tick.yml · backup.yml
```

| Tree | Holds | Specified by |
| --- | --- | --- |
| [api/](api/) | the control plane (`POST /tick`), the 38-table schema of record, 14 migrations, five ingest adapters, the fact ledger, entity resolution, generation and its gate stack, the send path, the reply loop · about 40,500 lines of code and 27,600 of tests, across 75 test modules | §7, §11.13, Appendix B |
| [web/](web/) | the React client (S0, S1, S2, S3, S4, S5, S8, the keymap registry, Search) and the five-rule CI design gate · 128 tests | §6, §6.6 |
| [site/](site/) | the public site, built with Vite: the home page and its film, sign-in, early access, and the four legal documents rendered as pages | [24 · Deployment](docs/24-deployment.md) |
| [data/seed/](data/seed/) | `india-startups.json`, the sample a fresh database starts with, and how it was built | [its README](data/seed/README.md) |
| [docs/](docs/) | the design language, screens, components, flow and voice, art direction, the gap register, deployment | §6 |
| [docs/adr/](docs/adr/) | six decision records, each closing a numbered gap | Appendix F |
| [eval/](eval/) | the retrieval and gate harnesses, and the committed results | §8 |
| [ops/](ops/) | backup, manifest, restore drill, pruner, the soak harness | §9.9, §10.2 |
| [.github/workflows/](.github/workflows/) | `ci.yml`, `site.yml`, `tick.yml`, `backup.yml` | §6.6, §7.2, §9.9 |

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
| **Public site** | Vite · plain HTML, CSS and modules | static pages with no framework to ship; publishing is a manual decision, not a side effect of merging |
| **Operations** | Docker Compose · GitHub Actions cron | a scheduled `POST /tick` instead of an always-on worker, so it fits a free tier |

---

## Documentation map

The README is the summary. The reasoning lives in these documents:

| If you want to know… | Read |
|---|---|
| what the product is for, and why it ranks on warrant | [01 · Product thesis](docs/01-product-thesis.md) · [20 · The field](docs/20-the-field.md) · [PLAN.md](PLAN.md) |
| how the system is put together | [02 · Architecture](docs/02-architecture.md) · [03 · Data model](docs/03-data-model.md) · [BLUEPRINT.md](BLUEPRINT.md) |
| where the data comes from, and how founders are found | [04 · Ingestion](docs/04-ingestion.md) · [21 · Founder emails](docs/21-founder-emails.md) · [the seed](data/seed/README.md) |
| how candidates are ranked | [05 · Matching & ranking](docs/05-matching-ranking.md) |
| how a letter is written and checked | [06 · Email engine](docs/06-email-engine.md) · [08 · LLM engineering](docs/08-llm-engineering.md) · [09 · Evaluation](docs/09-evaluation.md) |
| how it sends, and what it does with replies | [07 · Sending & replies](docs/07-sending-replies.md) |
| how it is run, secured and paid for | [10 · Observability & ops](docs/10-observability-ops.md) · [11 · Security & compliance](docs/11-security-compliance.md) · [12 · Costs & scale](docs/12-costs-scale.md) · [24 · Deployment](docs/24-deployment.md) |
| how it looks and feels, and why | [15 · Design language](docs/15-design-language.md) · [16 · Screens](docs/16-screens.md) · [17 · Components](docs/17-components.md) · [18 · Flow & voice](docs/18-flow-and-voice.md) · [19 · Art direction](docs/19-art-direction.md) |
| how it is tested | [13 · Testing](docs/13-testing.md) |
| what is still missing | [23 · Release readiness](docs/23-release-readiness-gaps.md) · [22 · Completeness audit](docs/22-product-completeness-audit.md) · [14 · Roadmap](docs/14-roadmap.md) · [00 · Open gaps](docs/00-open-gaps.md) |
| why a specific decision was made | [ADR-0001 … 0006](docs/adr/) |
| how to contribute, and how to report a vulnerability | [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) · [CODEOWNERS](CODEOWNERS) |
| the legal terms | [Terms](docs/legal/terms.md) · [Privacy](docs/legal/privacy.md) · [Data processing](docs/legal/data-processing.md) · [Acceptable use](docs/legal/acceptable-use.md) |

---

## Contributing and security

Read [CONTRIBUTING.md](CONTRIBUTING.md) first. Its one rule is that
[BLUEPRINT.md](BLUEPRINT.md) is the specification and is binding: a change that
contradicts it is wrong, or the blueprint is, and settling which is part of the
work. [CODEOWNERS](CODEOWNERS) names the paths that are expensive to get wrong,
such as migrations, the schema of record and the account layer, so they always
get a second look.

To report a vulnerability, follow [SECURITY.md](SECURITY.md), and please don't
open a public issue. This system holds other people's names, roles and work
addresses, so a public report is a working exploit until it is fixed.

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
