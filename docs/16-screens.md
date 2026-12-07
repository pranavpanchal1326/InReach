# 16 — Screens & interactions

Five screens from the brief, plus the two admin surfaces that make the system legible.
Each one names the **signature interaction** — the thing it does that no competitor does,
and that falls out of the architecture rather than being decorated on.

---

## S1 — Intake: "what we read", in situ

Mapped's best idea is the *"What Mapped read"* panel: extracted facts shown back, as
fields, correctable. Extraction will be wrong, and a user who corrects it is a user who
believes the rest.

We extend it in one specific way. Rather than a list of fields divorced from their source,
**the facts are shown on the user's own resume, where they came from.**

```
┌─────────────────────────────────────────┬────────────────────────────┐
│  your resume                      PDF   │  WHAT WE READ          15  │
│                                         │                            │
│  ┌───────────────────────────────────┐  │  EDUCATION                 │
│  │ Pranav Panchal                    │  │  ▸ B.Tech CSE, VIT  ✓      │
│  │ ░░░░░░░░░░░░░ ← mark              │  │    2019–2023               │
│  │                                   │  │                            │
│  │ EXPERIENCE                        │  │  EMPLOYERS                 │
│  │ Jodo · Backend Engineer           │  │  ▸ Jodo  2023–2025   ✓     │
│  │ ▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓ ← marked span   │  │    Backend Engineer        │
│  │ Built billing migration from      │  │                            │
│  │ Stripe to Razorpay, owned         │  │  SKILLS         typed      │
│  │ webhook replay                    │  │  ▸ Go         language  ✓  │
│  │                                   │  │  ▸ Postgres   infra     ✓  │
│  │ SKILLS                            │  │  ▸ Razorpay   domain    ?  │
│  │ Go, Postgres, Razorpay, Docker    │  │    ↳ payments integration  │
│  └───────────────────────────────────┘  │      is this right?  y / n │
│                                         │                            │
│  ← 1 of 2                               │  3 unread · 1 uncertain    │
└─────────────────────────────────────────┴────────────────────────────┘
```

**Signature interaction — bidirectional in-situ provenance.** Moving through the fact list
marks the exact span in the rendered resume that produced it. Click a span in the resume,
the fact marks. The relationship is spatial and visible, not implied by a label.

Why it matters beyond polish: it makes a *wrong* extraction obvious. A fact with no
highlighted source is a hallucinated fact, and the interface shows that by omission. The
user does not have to audit a list — the missing highlight audits it for them.

It is also **symmetry**, which is the real argument. The whole product's promise is that
every claim about a founder is traceable to a source. Holding the user's own data to the
same standard on the first screen establishes the contract before anything is at stake.

**Uncertain facts are marked `?`, not hidden.** Low-confidence extractions ask a yes/no
question inline. Three taps to confirm beats a silent wrong fact propagating into forty
emails.

### Voice capture, framed as a favour rather than a form

Asking for writing samples sounds like homework. Frame it as the thing it is:

> **Write like you, not like a model.**
> Paste two or three things you actually wrote — a WhatsApp message to a colleague, a
> paragraph from anything, a few commit messages. We measure how you write and throw the
> samples away.

Then **show the measurement**, which makes it feel like calibration rather than
surveillance:

```
  we read you as    short sentences · 11 words avg
                    contractions  usually
                    greeting      none
                    sign-off      first name only
                    register      direct, light hedging
```

"We throw the samples away" is true ([11](11-security-compliance.md)) — the system keeps
ten numeric features, not the prose. Saying so, on the screen where the ask happens, is
both honest and the reason people will do it.

---

## S2 — The list: tiers, not ranks

Mapped shows `Rank · Person · Role · Firm · Location · Connection`. That is a spreadsheet,
and it has two problems.

**Problem 1: rank implies precision the model lacks.** Position 7 versus position 8 is
noise. Presenting it as an ordinal asserts a confidence the scoring does not support.

**Problem 2: the name is the least informative column.** The user does not know these
people. Leading with a name they have never heard, in the leftmost position, wastes the
most valuable real estate on screen.

So: **tiers instead of ranks, and reason-first rows.**

```
┌──────────┬──────────────────────────────────────────────────────────────────┐
│ TIERS    │  STRONG MATCH · 6                                        ⌄       │
│          │  ──────────────────────────────────────────────────────────────  │
│ ▸ strong │   same Go + Postgres stack · raised seed 3w ago · hiring backend │
│     6    │   Aditi R · CTO, Jodo · Bengaluru        ▁▂▅█▆▃  ✓ confirmed    │
│ ▸ worth  │  ──────────────────────────────────────────────────────────────  │
│    14    │   you both shipped UPI autopay · ex-Razorpay, 2019–21            │
│ ▸ thin   │   Karthik M · Founder, Setu · Bengaluru  ▁▁▃▅▂▁  ✓ verified     │
│    23    │  ──────────────────────────────────────────────────────────────  │
│          │                                                                  │
│ FILTERS  │  WORTH A LOOK · 14                                       ⌄       │
│ sector   │  ──────────────────────────────────────────────────────────────  │
│ stage    │   adjacent domain — payments → lending                          │
│ city     │   Neha S · Founder, Kaleidofin · Chennai ▁▁▁▂▁▁  ? probable     │
│ ⌁ hiring │                                                                  │
│          │  THIN EVIDENCE · 23            we don't recommend writing  ⌃     │
│          │  ──────────────────────────────────────────────────────────────  │
└──────────┴──────────────────────────────────────────────────────────────────┘
```

**Signature interaction — the declined tier stays visible.** `THIN EVIDENCE · 23 — we
don't recommend writing` is collapsed but present, and expandable to see exactly what is
missing for each.

This is the Don't-Send gate ([06](06-email-engine.md)) made legible at list level, and it
is counterintuitive: showing the user 23 rejections makes the 6 recommendations feel
*earned*. Hiding them would just look like a shorter list. A tool that visibly declines is
a tool whose recommendations mean something.

**The signal strip** `▁▂▅█▆▃` is the receptivity differentiator, drawn. 80px, a 90-day
axis, event glyphs: filled circle = funding, square = job posted, tick = commit activity.
At a glance it answers *is this company in motion?* — the question Mapped cannot ask
because it has no concept of now.

**Reason text is generated by the scorer**, not written here. It is the same string the
features emit ([05](05-matching-ranking.md) §the inversion). One computation; the list
row, the profile summary and the email's first line are three renderings of it.

Keyboard: `j/k` rows, `shift+j/k` tiers, `enter` profile, `d` draft, `x` dismiss (which
is a training label, not a hide), `/` filter, `cmd+k` palette.

---

## S3 — Profile: the timeline is the spine

Mapped shows experience as a logo list. We have **temporal affiliations**
([03](03-data-model.md)), so the correct primary object is a timeline — and it makes the
warrant checkable rather than asserted.

```
  Aditi R · CTO, Jodo · Bengaluru                        ✓ aditi@jodo.in
  ────────────────────────────────────────────────────────────────────────

   2017        2019        2021        2023        2025        now
   ├───────────┼───────────┼───────────┼───────────┼───────────┤
   │  Razorpay · Senior Engineer       │                        │
   │           ▓▓▓▓▓▓▓▓▓▓▓▓▓▓          │                        │
   │                      │  Jodo · CTO, co-founder             │
   │                      │  ▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓  │
   │                                                            │
   │  YOU                 │  Jodo · Backend Engineer            │
   │                      │          ▒▒▒▒▒▒▒▒▒▒▒▒▒▒             │
   │                                   ╰─ overlap: 18 months ─╯ │
  ────────────────────────────────────────────────────────────────────────

  WHY THIS PERSON
   ▸ you overlapped at Jodo for 18 months, 2023–2025        ✓ strong
   ▸ their backend is Go + Postgres; you shipped both       ✓ strong
   ▸ hiring a backend engineer, posted 6 days ago           ✓ strong
   ▸ raised a $4M seed three weeks ago                        timing
   — stack signal from 7 public repos                       ⊘ no careers page
```

**Signature interaction — the overlap is drawn, not claimed.** Two bars on a shared axis
with the intersection measured. *"You both worked at Jodo"* is a sentence that can be
wrong; a drawn 18-month overlap is checkable in one glance, and if the system got the
dates wrong, the user sees it immediately.

This is the screen that makes the temporal data model worth its complexity. It is also the
screen that prevents the worst email in the product — congratulating someone on a company
they left — because the user would *see* the bar had ended.

**Abstentions are shown as `⊘`, not omitted.** *"no careers page"* tells the user why
`need_fit` is missing, which is the difference between a thin profile and a bad one
([05](05-matching-ranking.md) §abstention).

---

## S4 — Draft review: the page and the rail

The most important screen. Two mechanisms, and both are earned by the architecture rather
than invented for the UI.

```
┌──────────────────────────────────────────────┬─────────────────────────────┐
│                                              │  EVIDENCE            8 of 22│
│   ┌────────────────────────────────────────┐ │                             │
│   │                                        │ │  ┌─────────────────────────┐│
│   │  To    aditi@jodo.in      ✓ confirmed  │ │  │ ▌shipped UPI autopay    ││ ← marked
│   │  Subj  razorpay migration              │ │  │  changelog · 9 Mar      ││
│   │  ──────────────────────────────────────│ │  │  rare  ▓▓▓▓▓▓▓░  1/300  ││
│   │                                        │ │  └─────────────────────────┘│
│   │  Hi Aditi,                             │ │  ┌─────────────────────────┐│
│   │                                        │ │  │  backend is Go+Postgres ││
│ ▌ │  Saw you moved billing off Stripe to   │─┼─▶│  github · 7 repos       ││
│   │  Razorpay in March.                    │ │  └─────────────────────────┘│
│   │                                        │ │  ┌─────────────────────────┐│
│   │  I did the same migration at Jodo last │ │  │  hiring backend eng     ││
│   │  year — the webhook replay was the     │ │  │  careers · 6d ago       ││
│   │  painful part.                         │ │  └─────────────────────────┘│
│   │                                        │ │                             │
│   │  You're hiring a backend engineer; I   │ │  ⌄ 14 considered, not used  │
│   │  write Go and Postgres.                │ │                             │
│   │                                        │ │  ── GATES ────────────────  │
│   │  Worth a 15-minute call this week?     │ │  struct ✓  phrase  ✓        │
│   │                                        │ │  burst  ✓  specific ✓       │
│   │  Pranav                                │ │  nli    ✓  swap  0.42 ✓     │
│   └────────────────────────────────────────┘ │  perplex ✓                  │
│                                              │                             │
│   only-for-them ████████░░  high             │  ⌥R redact   ⌥G forensics    │
├──────────────────────────────────────────────┴─────────────────────────────┤
│  j/k sentence · x cut · r regenerate · e edit · ⏎ approve · ⌥R redact      │
└────────────────────────────────────────────────────────────────────────────┘
```

### Signature interaction 1 — sentence-level review, stolen from code review

The best idea in this document, and it is not ours: **GitHub's accept/reject-per-hunk.**

A monolithic textarea asks the user to *rewrite*. But they do not want to rewrite — they
want to **approve**. And the draft is already structured as sentences bound to facts
([06](06-email-engine.md)), so the sentence is the natural atomic unit of judgment.

```
  j / k    move between sentences (the marked bar ▌ moves; its evidence marks)
  x        cut this sentence
  r        regenerate this sentence only, same bound facts
  shift+r  regenerate using a different fact (picker from the rail)
  e        edit inline
  ⏎        approve the draft
```

Four consequences, none cosmetic:

1. **Review becomes faster than editing.** Forty drafts at three keystrokes each is a
   different product from forty textareas.
2. **Rejection is training signal.** A user who always cuts the third sentence is telling
   the generator something, and it feeds the per-user prior
   ([05](05-matching-ranking.md) §learned prior).
3. **Regeneration is surgical.** Re-rolling one sentence rather than the whole email means
   the user never loses a line they liked — the single most frustrating thing about every
   AI writing tool.
4. **The architecture is visible.** Fact-binding is not an invisible implementation
   detail; it is the thing the user manipulates.

### Signature interaction 2 — the redaction test

`⌥R` strikes out every person-specific element. **What remains is what would have been
sent to anyone.**

```
   ░░░░░░░░░░                                  ← Hi Aditi,

   Saw you moved ░░░░░░░ ░░ ░░░░░░ ░░ ░░░░░░░  ← billing off Stripe / Razorpay / March
   ░░ ░░░░░░

   I did the same ░░░░░░░░░ ░░ ░░░░ ░░░░ ░░░░  ← migration / Jodo / last year
   — the ░░░░░░░ ░░░░░░ was the painful part.

   You're hiring a ░░░░░░░ ░░░░░░░░; I write   ← backend engineer
   ░░ ░░░ ░░░░░░░░.                            ← Go and Postgres

   Worth a 15-minute call this week?           ← nothing redacted: generic

   ░░░░░░                                      ← Pranav

   ▁▁▁▁  12 of 61 words survive redaction.  Low. Good.
```

This is gate 6 — the swap test — rendered **visually instead of numerically**.

A meter reading `0.42` has to be believed. A page with almost nothing left on it is
*self-evident*. And the inverse case is just as instructive: a generic draft survives
redaction almost intact, and the user sees a wall of readable text that could go to
anyone. No explanation needed.

It also teaches. A user who toggles redaction a few times learns what specificity actually
is, and starts writing better edits themselves. The best interface for a quality metric is
one that makes the user better at the thing, not one that scores them.

### The refusal state

When the Don't-Send gate fires, this screen does not show an error. It shows the shortfall:

```
   ┌──────────────────────────────────────────────┐
   │                                              │
   │   Not enough to write honestly.              │
   │                                              │
   │   We found 1 usable fact about Acme:         │
   │     ▸ seed-stage, Bengaluru    (true of 312  │
   │                       others in your list)   │
   │                                              │
   │   No public repos · no careers page ·        │
   │   no changelog · no founder writing          │
   │                                              │
   │   You could:                                 │
   │     ▸ add your own angle    (we'll build     │
   │       the email around it)            ⌥A    │
   │     ▸ skip this one                    x    │
   │                                              │
   └──────────────────────────────────────────────┘
```

Designing the refusal well is what makes it read as **integrity rather than failure**. The
user sees exactly what is missing, gets an escape hatch that keeps them in control, and
learns that the system's recommendations are worth something *because* it declines.

---

## S5 — Track: threads, and the referral graph

Not a funnel chart. Funnels are a CRM's view of people, and this product's thesis is that
replies are the unit, not sends.

```
  ────────────────────────────────────────────────────────────────────
   Aditi R · Jodo                                       ● replied 2d
   ├─ 2 Dec 09:14   sent
   ├─ 2 Dec 09:31   opened?  — we don't track opens  ⓘ
   └─ 4 Dec 11:02   replied · interested
                    "happy to chat — Thursday 4pm?"            ⌥→ book
  ────────────────────────────────────────────────────────────────────
   Karthik M · Setu                                     ⤳ referred
   ├─ 1 Dec 10:00   sent
   ├─ 3 Dec 18:22   replied · referral
   │                "not me — talk to Ananya, she runs platform"
   └─ 3 Dec 18:25   ⤳ Ananya V · Setu · draft ready
                       warrant: Karthik suggested I write to you
  ────────────────────────────────────────────────────────────────────
   Neha S · Kaleidofin                                  ○ no reply 6d
   └─ follow-up      ⊘ held — no new fact since                 ⓘ
  ────────────────────────────────────────────────────────────────────
```

Three deliberate things on this screen:

**`opened? — we don't track opens ⓘ`.** We removed tracking pixels on purpose
([07](07-sending-replies.md)) — they hurt deliverability and surveil the recipient. Saying
so where the user expects an open rate turns a missing feature into a stated value. The
tooltip explains the trade.

**The referral is drawn as a branch.** A reply that redirects you is the highest-value
event in cold outreach and Mapked does nothing with it. Here it visibly **grows the
graph**: the new person appears indented under the referral, already carrying the only
warrant that matters. The screen makes *"the graph is the asset, not the list"* something
the user watches happen.

**`⊘ held — no new fact since`.** The follow-up rule is visible: no new fact, no
follow-up. The user sees the system declining to send a bump, which is both the honest
behaviour and a small ongoing demonstration that the tool is on their side rather than on
the side of volume.

---

## S6 — Draft forensics (admin): the walkthrough screen

Maximum density, mono, no apology. Shows for one draft: the full evidence set with scores
*including rejected facts and why*, the exact prompt sent, raw model output, every gate
verdict with spans, and regeneration history.

```
 draft 7f3a… · person a71… · prompt outreach@v6 · qwen2.5:7b · 18.4s · 6,812 tok
 ────────────────────────────────────────────────────────────────────────────────
 EVIDENCE                             rel   spec   rec   obv    → selected
  f.a1f  shipped UPI autopay          0.81  0.94  0.92  0.10      ✓  rank 1
  f.b7c  backend Go + Postgres        0.93  0.71  0.60  0.15      ✓  rank 2
  f.e9a  hiring backend eng, 6d       0.88  0.66  0.98  0.20      ✓  rank 3
  f.c22  "building AI for India"      0.40  0.02  0.30  0.95      ✗  spec < floor
  f.d81  seed-stage, Bengaluru        0.35  0.04  0.50  0.60      ✗  true of 312
 ────────────────────────────────────────────────────────────────────────────────
 GATES          struct ✓ · phrase ✓ · burst 0.47 ✓ · spec 0.14 ✓
                nli s1 0.91 s2 0.88 s3 0.94 ✓ · swap 0.42 ✓ · perplex −2.81 ✓
 HISTORY        v1 ✗ nli s2 0.41 ("congrats on the Series A" ⊄ "$4M seed")
                v2 ✓ regenerated s2 only
 ────────────────────────────────────────────────────────────────────────────────
```

This is the **best screen for a walkthrough** and worth building well for that reason
alone. It answers *"why does it say that?"* in one page, and the `HISTORY` row — showing
the NLI gate catching a fabricated Series A and regenerating only that sentence — is the
single most persuasive artifact the project can produce. It demonstrates in four lines
what the whole email engine is for.

---

## Cross-cutting

### Command palette (`cmd+k`)

The one concession to discoverability, and it is also where the system's own state lives:
jump to a person or company, run an action, **and** inspect — `refresh evidence`,
`re-score`, `why is this blocked?`, `source health`. A palette that only navigates wastes
the affordance.

### Status bar

24px, always present: a contextual keymap on the left, pipeline state on the right
(`enriching 12 · generating 3 · queue 41`). Background work is visible without being
intrusive — a job system the user cannot see is a job system they do not trust.

### Empty states, each doing work

| State | Content |
| --- | --- |
| no resume yet | the single next action, nothing else on screen |
| no candidates | which filter excluded them, with a one-key undo |
| all drafts blocked | the gate distribution — this is diagnosis, not an apology |
| source stale | which source, how old, what it affects — never a silent degradation |

### What gets built, honestly

- S1, S2, S4 built properly. They are the product.
- S3 and S5 built, slightly rougher — the timeline and the referral branch are the parts
  that must work.
- S6 built well; it is the walkthrough screen.
- Company inspector ([10](10-observability-ops.md)) built, dense and plain.
- Mobile: does not break. Not designed. This is a desktop review tool and pretending
  otherwise would be the kind of unforced claim the rest of this plan avoids.
