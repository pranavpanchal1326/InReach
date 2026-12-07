# 15 — Design language

> **Identity superseded by [19 — Art direction](19-art-direction.md).** The metaphor,
> typography and colour below were genre-conformant — the 2024–26 consensus of tasteful
> software rather than an identity true to this product. Doc 19 replaces them.
> Everything structural here still stands: the reading measure driving the grid, density
> by task, the three reasons for motion, the ban list, accessibility, references.

## The emotional brief, which is not efficiency

Mapped's design optimises throughput, and correctly: an IB sophomore sends 250 emails a
week as a numbers game. Volume is the task, so speed is the design.

Our user is in a different state. They are job-hunting — repetitive, demoralising — and
about to send something **in their own name** to a stranger who might become their boss.
Forty times. What they actually fear is not slowness. It is **embarrassment**: sending
something that makes them look like a spammer, or a fool, or someone who did not read.

So the emotional job is converting anxiety into **standing**:

> The interface must make the user feel they did the research — because they must be able
> to defend every sentence if the founder replies *"how do you know that?"*

That is a sharper requirement than "trust the AI". It means provenance is not a
transparency feature bolted on for comfort. It is **preparation for a conversation the
user is about to have.** Every design decision below derives from that sentence.

## The metaphor: desk, not dashboard

Every outreach tool — Apollo, Instantly, Lemlist, Smartlead — looks like Salesforce:
dark chrome, dense tables, funnel charts, a CRM's worldview where people are records in a
pipeline. Mapped is cleaner but still fundamentally a ranked table plus a compose box.

The metaphor here is a **researcher's desk**: a page being marked up, with sources in the
margin. Warm ground, ink type, one annotation colour. Correspondence, not CRM.

This is not decoration. The product's two core objects are *a document* and *its
citations*, and the desk metaphor is the only one in which margin notes are native. It
also makes a differentiating claim legible at a glance: this tool is about letters, not
about volume.

**Light by default** — a deliberate contrarian call. Dark-first is now the AI-product
default, which makes it generic, and a warm paper ground reads as correspondence rather
than as terminal. Dark mode exists and is good, and in it **the draft surface stays a lit
page on a dark desk** — the composition object remains physical. One rule, two themes.

## Typography: three registers because there are three kinds of truth

Most interfaces have one typeface and a size ramp. This product holds three
epistemically different kinds of content, and type should encode that:

| Register | Content | Face | Why |
| --- | --- | --- | --- |
| **Interface** | labels, navigation, state, counts | **Schibsted Grotesk** | a grotesque with tighter apertures and more character than Inter; still neutral enough for dense UI |
| **Prose** | the draft body, the founder's own words in replies | **Newsreader** | a reading serif, variable with real optical sizing. The draft is *writing*, and must not look like system output |
| **Evidence** | facts, source URLs, IDs, scores, timestamps | **Commit Mono** | evidence is data; data is monospace. Also makes a fact visually uncopyable-as-prose |

All three are free and openly licensed. None is Inter, Geist or JetBrains Mono — not out
of contrarianism but because those three are the fingerprint of a generated interface.

### The serif decision, and its honest caveat

Rendering the draft in a reading serif is the single most consequential typographic
choice here. In UI sans, a generated email looks like **output**; in Newsreader it looks
like **a letter someone wrote**, which is exactly the judgment the user needs to make — is
this good writing? — and sans actively impedes it.

The caveat, stated rather than hidden: **the email sends as plain text**
([07](07-sending-replies.md)), so the recipient sees their own client's font. The
composer's typography serves *judgment*, not fidelity. That is a defensible trade and it
should be said out loud rather than discovered.

### Scale

A 1.2 ratio, not 1.25 or the golden ratio — dense interfaces need close steps, and wide
ratios force either cramped body text or shouting headings.

```
11 / 12 / 13 / 15 / 18 / 22 / 28      interface  (px, Schibsted)
15 / 17 / 20                           prose      (Newsreader, 1.55 line-height)
11 / 12 / 13                           evidence   (Commit Mono)
```

Interface text is 13px default. Prose is 17px at 1.55 — reading measure, 62–68 characters,
which fixes the draft column width at ~520px and therefore fixes the whole layout grid.
The reading measure drives the layout, not the reverse.

Variable-font axes actually used: Newsreader's optical size (`opsz`) set per size step,
and weight at 400/500/600 only. Three weights. A ramp of six is a tell.

## Colour: functional, rationed, warm

Colour here is **data**, not brand. It must encode confidence tier, fact status, gate
verdict, receptivity heat and send state — and nothing else. Anything decorative competes
with signal.

```
GROUND (warm — never blue-black)
  paper        #FAF8F4      light ground
  page         #FFFEFC      the draft surface, slightly lighter than ground
  desk-night   #14120F      dark ground
  page-night   #1C1917      the draft surface in dark mode

INK
  ink-900      #1A1715      body
  ink-600      #57514A      secondary
  ink-400      #8A8178      tertiary, metadata
  rule         #E6E0D7      hairlines

SIGNAL  (one accent, used as an annotation pen)
  mark         #C2410C      attention, selection, the active binding
  mark-wash    #FDEBD9      its 8% ground

SEMANTIC  (muted, never saturated)
  confirmed    #2F6F5E      teal-green — confirmed facts, verified addresses
  caution      #9A6B1F      ochre — probable, unverifiable, soft warnings
  oxide        #9B3A2E      muted red — gate failures, hard bounces, blocked sends
```

**One accent.** `mark` is the only bright colour in the interface, and it means one thing:
*this is the thing currently connected to the thing you are looking at.* When the user
moves through sentences, exactly one evidence card is marked. Scarcity is what makes it
read instantly.

Semantic hues are deliberately desaturated so that a screen with six statuses on it does
not look like a parade. Saturated success-green and error-red are a tell.

**No gradients. Anywhere.** Not in buttons, not in borders, not behind headings.

### Corrections from running the palette validator

The first version of this palette was wrong in three ways, caught by running a
validator rather than by eyeballing it. Recorded here because the corrections are
load-bearing.

**1. `confirmed` and `ink-400` fail as chart colours.** As a categorical pair they came
out at normal-vision ΔE 13.8 — below the floor of 15, meaning full-colour readers
struggle to tell them apart — and both fell below the chroma floor, so they read as
grey. They remain correct as **status** colours (text and badges, where only contrast
matters); they are simply not usable as adjacent marks in a visualisation. Status
palette and categorical palette are different things, and conflating them was the error.

**2. Visualisations need a validated second hue.** Any chart with two series needs real
separation. The validated pair:

```
VIZ CATEGORICAL  (charts only — never interface chrome)
  viz-1   #C2410C  light   /  #E8661F  dark      "them"
  viz-2   #1D5FA8  light   /  #4E9BE0  dark      "you"
```

Verified against the real `paper` and `desk-night` surfaces: normal-vision ΔE 30.1,
protan 21.9, tritan 30.8, contrast ≥ 3:1, chroma floor passed, in both modes.

The cool blue breaks the one-accent rule, so its scope is bounded explicitly: **`viz-2`
appears only inside visualisations, as the second categorical slot, and never in
interface chrome.** A data requirement overrides an aesthetic rule; a scope boundary
keeps the rule meaningful everywhere else.

**3. The receptivity ramp was multi-hue, which is simply a bug.** It went `rule →
caution → mark` — three hues for a sequential scale, which misstates magnitude. A
sequential scale is **one hue, light to dark**, with monotonic lightness:

```
RECEPTIVITY  (sequential, single hue, OKLab L verified monotonic)
  #FBE3D2  0.931      #F3BC94  0.835      #E58B4F  0.720
  #C2410C  0.553      #8A2B06  0.430
```

This is the only sequential encoding in the product, because receptivity is the only
genuinely continuous quantity on screen.

## Space, grid, density

Base unit **4px**. Density varies by task, on purpose — a designer who applies one density
everywhere has not thought about the tasks:

| Surface | Row height | Rationale |
| --- | --- | --- |
| Candidate list | 44px, 8px vertical rhythm | scanning. Dense, Bloomberg-adjacent |
| Evidence rail | 60–90px cards, 12px gaps | comparison. Needs room to be legible at a glance |
| Draft page | 32px block spacing, 48px page padding | reading and judgment. Generous |
| Admin / forensics | 28px rows, 11px mono | diagnosis. Maximum density, no apology |

**Panes, not pages.** A three-pane shell, resizable, with keyboard focus movement between
panes:

```
┌──────────┬─────────────────────────────┬──────────────────┐
│ NAVIGATOR│  SUBJECT                    │  EVIDENCE RAIL   │
│ 220px    │  flex, draft col 520px      │  320px           │
│          │                             │                  │
│ tiers    │  list  ·or·  draft page     │  fact cards      │
│ filters  │                             │  source links    │
│ saved    │                             │  considered/     │
│          │                             │   rejected       │
└──────────┴─────────────────────────────┴──────────────────┘
                 status bar · contextual keymap · 24px
```

Not `max-w-4xl mx-auto`. This is a working tool, and centred-column layouts are for
marketing pages. The persistent keymap in the status bar is borrowed from Vim's statusline
and Superhuman: **the power is advertised, not hidden.**

## Motion

The place where generated interfaces are most obvious, so the rules are strict.

**Three legitimate reasons for motion.** Nothing else moves:

1. **Spatial continuity** — something genuinely moved; show where it went.
2. **State feedback** — confirm an action the user took.
3. **Legible waiting** — exactly one place, below.

**Banned:** entrance animations on content. Content appearing is not an event. No
fade-in-up, no stagger-on-scroll, no `animate-pulse` skeletons.

```
duration   120ms  state feedback
           180ms  spatial movement
           0ms    content appearing
easing     cubic-bezier(0.2, 0, 0, 1)    fast out, settle
           never ease-in-out on UI
reduced-motion:  remove motion entirely, do not merely shorten it
```

### The one expressive moment: generation as visible research

Local generation takes 15–25 s ([12](12-costs-scale.md)). That wait is the product's
only unavoidable performance, and Mapped's answer — *"Your emails are generating, we'll
notify you"* — is dead time.

Ours makes the wait the trust-building moment, in three phases:

**Phase 1 (0–2 s) — evidence selection.** Candidate facts appear in the rail at low
contrast. The selected ones gain weight; the rejected ones recede into a collapsed
*"14 considered"* group. The user watches the system choose what to say.

**Phase 2 (2–20 s) — binding.** Sentences stream onto the page. As each one lands, a
hairline connector draws from the sentence to its evidence card, which marks. The
fact-binding architecture becomes visible as a physical relationship.

**Phase 3 — adjudication.** Gate chips resolve left to right. A failure marks the
offending span in `oxide`, and regeneration visibly re-runs **that sentence only.**

This is a performance of research, and it is *earned* — it is not a decorative loader, it
is a faithful rendering of what the pipeline is actually doing. It is also the single best
argument that the system did real work, delivered at exactly the moment the user is
deciding whether to believe it.

## The anti-slop ban list

The email engine has a phrase blocklist ([06](06-email-engine.md)). Visual design needs
the same, for the same reason: these are the tells, and naming them is what makes avoiding
them a check rather than an intention.

| Banned | Why it is a tell |
| --- | --- |
| violet/indigo → blue gradients | *the* generated-AI-product palette |
| glassmorphism, `backdrop-blur` cards | 2021 decoration, zero information value |
| `rounded-2xl` + `shadow-lg` on everything | a default, not a decision. Here: 4px radius, hairlines, no shadows except the draft page's single 1px lift |
| Inter / Geist / JetBrains Mono at default weights | the generated-interface fingerprint |
| gradient text headings | |
| emoji as iconography | |
| `max-w-4xl mx-auto` centred columns | marketing layout applied to a tool |
| three-column feature grids, lucide icons in circles | |
| `animate-pulse` skeleton shimmer | pretends to load; says nothing |
| dark mode as `bg-zinc-900 / text-zinc-100` | cold, default, characterless |
| untouched shadcn defaults | default radius + default ring is instantly recognisable |
| fade-in-up with stagger on scroll | |
| 6-step weight ramps, 5 accent colours | unrationed = undesigned |
| a percentage as a confidence display | see below |

### No percentages

`87% match` is banned as a principle, not a style. It implies a precision the model does
not have, and it invites a distrust the user cannot argue with. Reasons can be checked; a
number can only be believed or doubted.

So confidence is always rendered as **either a reason or a tier**:

> *"3 strong overlaps — same Go+Postgres stack, raised 3 weeks ago, hiring backend"*

never `0.81`. This is the same discipline as the ranking inversion in
[05](05-matching-ranking.md): if it cannot be said in a sentence a human would say out
loud, it does not go on screen.

## Components to build properly

Seven. These *are* the product; everything else can be plain and unremarkable.

| Component | Why custom |
| --- | --- |
| **Evidence card** | fact text, source domain, age, specificity, selected/considered state, marked state |
| **Signal strip** | 80px, 90-day axis, event glyphs — the receptivity differentiator, drawn |
| **Sentence row** | the draft's atomic unit: text, binding indicator, accept/cut/regenerate |
| **Tier header** | collapsible group with count and the reason the tier exists |
| **Redaction toggle** | the only-for-them test, below |
| **Provenance link** | bidirectional sentence ↔ evidence highlight; keyboard-reachable |
| **Gate chip row** | seven verdicts, compact, expandable to the failing span |

Buttons, inputs, menus: plain, restrained, unbranded. Spending design effort on a button
while the evidence card is generic is the inversion that makes products look generated.

## Accessibility, as a constraint that improved the design

- Body contrast ≥ 7:1, all interface text ≥ 4.5:1. The warm palette was built against
  this, not corrected afterwards.
- **No hover-only information.** This killed the first version of the provenance
  interaction — hover is invisible to keyboard and touch, and a trust mechanism that
  requires suspicion plus a mouse does not get used. The evidence rail replaced it, and
  the rail is *better*: ambient rather than on-demand.
- `aria-describedby` wires each sentence to its evidence card, so the provenance
  relationship exists for screen readers rather than being purely visual.
- Focus rings: 2px `mark`, 2px offset, always visible, never `outline: none`.
- `prefers-reduced-motion` removes motion including the generation choreography, which
  falls back to a text progress list — legible, just not animated.

## References, and the specific thing taken from each

| Source | What |
| --- | --- |
| **Superhuman** | keyboard-first triage; speed as the product; the visible keymap |
| **Linear** | density with restraint; one accent; purposeful short motion; optimistic UI |
| **GitHub PR review** | **accept/reject per hunk** → the sentence-level review model in [16](16-screens.md). The single best steal here |
| **Readwise Reader** | highlight ↔ source as an ambient relationship, not a tooltip |
| **Granola** | generated content shown beside its source, not in place of it |
| **Bloomberg Terminal** | colour strictly as data; density without apology; no chrome |
| **Mercury / Ramp** | restraint and typographic quality in a data-heavy product |
| **Attio / Clay** | enrichment made legible as columns with provenance |
| **Mapped** | the three-step spine, "What Mapped read" as a correction surface, send-window jitter |
| **Apollo / Instantly / Lemlist** | **what to avoid** — the CRM worldview, where a person is a row in a funnel |

The Mapped steal worth naming: **"What Mapped read."** Showing the user the extracted
facts *and letting them be wrong* is the best idea in their product, because extraction
will be wrong and a user who corrects it is a user who trusts the rest. We extend it in
[16](16-screens.md) by showing the facts **in situ on the user's own resume**, so
provenance runs in both directions — their data and the founder's data are held to the
same standard.
