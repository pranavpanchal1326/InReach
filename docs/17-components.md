# 17 — Tokens & components

> Palette and type follow [19 — Art direction](19-art-direction.md). Component **C8
> (connector)** is superseded by doc 19 §M2: the margin carries both sources and marks,
> keyed by alignment rather than by a drawn line.

## Tokens

Two themes from one set of names. Dark mode is **selected**, never computed by
inversion — each step is chosen against its own surface.

```css
:root {
  /* ground — a document on a folder, not a page on paper */
  --folder:  #D6CCB6;   /* app ground: manila */
  --paper:   #FBFAF7;   /* content panes, the draft */
  --carbon:  #EFEAE0;   /* sent mail, secondary surfaces */
  --rule:    #C4B99F;   /* hairlines on folder */
  --rule-pg: #E4DFD4;   /* hairlines on paper */

  /* ink — typewriter black, warm.  contrast on --paper */
  --ink:     #171310;   /* 17.7:1  body */
  --ink-600: #554E45;   /*  7.9:1  secondary */
  --ink-400: #8A8178;   /*  3.7:1  METADATA ONLY — never body text */

  /* pen — the one accent: annotation, not error */
  --pen:      #A51C12;  /*  7.3:1 on paper · 4.8:1 on folder */
  --pen-wash: #F7DED9;

  /* visualisation categorical — charts only, never chrome */
  --viz-1: #A51C12;  --viz-2: #1D5FA8;

  /* receptivity — sequential, single hue, OKLab L verified monotonic */
  --heat-1: #F7DED9; --heat-2: #E8A79E; --heat-3: #D1665A;
  --heat-4: #A51C12; --heat-5: #71130C;

  /* type — Omnibus-Type superfamily + mono.  width axis does real work */
  --ui:    "Archivo", system-ui, sans-serif;          /* wght 400–600 */
  --band:  "Archivo Expanded", "Archivo", sans-serif; /* wdth 125 — bands, stamps */
  --tab:   "Archivo Narrow", "Archivo", sans-serif;   /* wdth 75 — dense metadata */
  --prose: "Faustina", Georgia, serif;                /* the draft */
  --mono:  "Martian Mono", ui-monospace, monospace;   /* evidence, typed matter */

  /* motion */
  --t-feedback: 120ms;  --t-move: 180ms;  --t-stamp: 90ms;
  --ease: cubic-bezier(0.2, 0, 0, 1);

  --radius:  4px;       /* one radius */
  --measure: 520px;     /* reading measure → drives the grid */
}

[data-theme="dark"] {        /* the file at night — bistre, not neutral black */
  --folder: #15130F;  --paper: #211D18;  --carbon: #1A1713;
  --rule:   #2A251E;  --rule-pg: #332C24;
  --ink: #F2EDE4;  --ink-600: #A79C8E;  --ink-400: #6E655B;
  --pen: #E0503C;  --pen-wash: #2E1612;
  --viz-1: #E0503C;  --viz-2: #4E9BE0;
}

@media (prefers-reduced-motion: reduce) {
  :root { --t-feedback: 0ms; --t-move: 0ms; --t-stamp: 0ms; }
}
```

### What does *not* change between themes

`--paper` stays **lighter than `--folder`** in both themes — the document is always on
top of the file. In dark mode the page is `#211D18`, not white: a true-white page on a
dark ground is harsh, and the goal is *lifted*, not *inverted*.

Also constant: glyph shapes in the signal strip, segment counts in bars, the number of
radius values (one), and the meaning of every token name.

---

## C1 — Evidence card

The product's most-used component. 320px rail width.

```
┌─────────────────────────────┐   anatomy
│▌shipped UPI autopay in March│   ← ① fact text, --prose 15px, max 2 lines
│ changelog · 9 Mar · 272d    │   ← ② source · date · age, --mono 11px, --ink-400
│ rare ▓▓▓▓▓▓▓░ 1 of 300      │   ← ③ specificity, 8 segments
└─────────────────────────────┘
 ▲ ④ binding bar, 2px
```

| State | Treatment |
| --- | --- |
| candidate | `--ink-600` text, no binding bar |
| selected | `--ink` text, binding bar `--rule` |
| **marked** | binding bar `--pen` 2px, ground `--pen-wash`, connector drawn |
| considered (rejected) | 55% opacity, source struck, collapsed into a count |
| focused | 2px `--pen` ring, 2px offset |

Heights: 60px compact, 90px with specificity shown. 12px gaps.

**Edge cases that will actually happen:** a fact longer than two lines truncates with a
middle ellipsis and reveals on focus — never on hover alone. A fact whose `source_url`
is dead shows the domain in `--caution` with a "source unreachable" note; the fact is
*not* silently dropped, because a user who was shown a citation yesterday must not find
it missing today without explanation.

---

## C2 — Signal strip (receptivity, drawn)

The differentiator from [05](05-matching-ranking.md), as a mark. 80×16px in list rows,
240×32px on the profile.

```
   ●       ▪  ▪       ▏▎▍▎▏ ▏
  ─────────────────────────────    90-day axis, 1px --rule
  −90d                      now
```

| Glyph | Event | Spec |
| --- | --- | --- |
| ● filled circle | funding round | r=2.5, `--ink`; **`--pen` if within 60 days** |
| ▪ square | job posted | 4×4, `--ink-600` |
| ▏ tick | commit activity | 1px wide, height ∝ weekly volume, `--ink-400` |

**One hue, shape-encoded.** Three colours here failed validation as a categorical set
([15](15-design-language.md) §corrections), and the fix is better than the original
intent: glyphs differ by **shape**, and colour is spent only on *recency* — the one
funding event inside the live 2–8 week window gets `--pen`. That keeps the accent
rationed and makes the strip answer its question in one glance: **is this company in
motion, and is the window open now?**

Marks are thin, the baseline is a recessive hairline, and there is no gridline, axis
label or legend in the 80px version — at that size it is a glyph, not a chart. The
240px profile version adds month ticks and a hover tooltip per event.

**Empty state:** the baseline hairline alone, plus `no signal` in `--mono` 11px
`--ink-400`. A flat line that could be read as "zero" must be labelled as "unknown" —
the abstention rule from [05](05-matching-ranking.md) applied to a visualisation.

---

## C3 — Overlap timeline

The profile spine ([16](16-screens.md) §S3). The only genuine two-series chart in the
product, so it is the only place `--viz-2` appears.

```
  2017      2019      2021      2023      2025     now
  ├─────────┼─────────┼─────────┼─────────┼─────────┤

  ███████████████                              Razorpay   ← viz-1, them
            ██████████████████████████████████ Jodo
            ░░░░░░░░░░░░░░░░░░░░░░░ ████████           ← viz-2, you
                                    ╰─ 18 months ─╯
```

- Bars **12px**, well under the 24px cap; 4px radius on the open end, square where an
  interval is still running.
- **2px surface gap** between any touching or adjacent bars — the separation is done by
  the ground colour, never by a stroke.
- Two series → **a legend is always present** (`them` / `you`), and because there are
  only two they are **also directly labelled** on the bars. Identity is never carried by
  colour alone.
- The overlap region gets a 2px surface ring where bars cross, and one direct label —
  `18 months` — which is the only number on the chart. Nothing else is labelled; the
  axis carries the rest.
- Axis ticks are years, in full, hairline, recessive.

**Why one direct label and not per-bar dates:** a number on every point is chaos and
goes unread. The 18-month overlap *is* the claim this chart exists to prove, so it is
the one value that earns a label. Everything else lives in the tooltip and the
accessible table.

---

## C4 — Only-for-them meter

A **figure**, not a chart. Secondary to the redaction view, which is the primary
representation ([16](16-screens.md) §S4).

```
  only-for-them  ████████░░  high
  12 of 61 words survive redaction
```

- Thin segmented bar, 8px, 10 segments, fully rounded ends, no baseline.
- **Fill carries severity**, from the status palette by band: high → `--confirmed`,
  medium → `--caution`, low → `--oxide`.
- **Track is a lighter step of the fill's own ramp**, not grey — so the state reads
  across the whole bar rather than only in the filled part.
- Label is a **band word** (`high` / `medium` / `low`), never a percentage. The
  no-percentages rule from [15](15-design-language.md) applies here most of all: `0.42`
  is exactly the kind of unarguable number that invites distrust.
- The stat line below uses sentence case, proportional figures (not `tabular-nums` —
  this is a standalone value, not a column).

---

## C5 — Sentence row

The draft's atomic unit, and the thing the user actually manipulates.

```
 ▌ Saw you moved billing off Stripe to Razorpay in March.    [x] [r] [e]
 ▲ gutter, 2px                                               ▲ on focus only
```

| State | Treatment |
| --- | --- |
| default | gutter `--rule` if bound, absent if unbound |
| **focused** | gutter `--pen`; its evidence card marks; connector drawn |
| edited by user | gutter `--caution` — a standing reminder that this sentence is theirs now |
| cut | struck, 40% opacity, collapses after 3s, undoable |
| regenerating | 1px determinate progress line beneath the sentence — the one sub-component permitted a running animation |

An **unbound sentence shows no gutter bar at all**, which makes it visually anomalous.
That is intentional: gate 1 should already have rejected it, so a missing gutter in the
UI is a visible bug rather than a silent one.

---

## C6 — Tier header

```
STRONG MATCH · 6                                              ⌄
──────────────────────────────────────────────────────────────
```

`--ui` 11px, letterspaced, `--ink-600`, hairline beneath, count always shown. The
declined tier is deliberately different:

```
THIN EVIDENCE · 23            we don't recommend writing      ⌃
```

Lower contrast (`--ink-400`), collapsed by default, with the reason stated inline
rather than hidden in a tooltip. Visible refusal is the point
([16](16-screens.md) §S2).

---

## C7 — Redaction layer

```
Saw you moved ░░░░░░░ ░░ ░░░░░░ ░░ ░░░░░░░ ░░ ░░░░░░
```

The critical implementation detail: **redacted spans must occupy exactly the metrics of
the text they replace.** Measure the span, render a block of `--rule` at that
width and the x-height, and do not reflow. If the paragraph reflows, the before/after
comparison is destroyed and the whole mechanism stops working.

A mode, not a toggle: `⌥R` holds it; `⌥⇧R` pins it. No animation on entry — the
comparison depends on the text staying put.

---

## C8 — Provenance connector (the visual signature)

A 1px hairline in `--pen` from the focused sentence's gutter to its evidence card's
left edge. **Orthogonal, not bezier** — a curve reads as decoration, a right-angled
connector reads as a diagram, and this is a technical relationship, not a flourish.

Exactly one visible at a time. 180ms to redraw when focus moves, following the gutter.
Hidden entirely under `prefers-reduced-motion` with the marked states alone carrying the
relationship.

This is the product's signature ([18](18-flow-and-voice.md) §signature): claim on one
side, source on the other, a line between them.

---

## C9 — Gate chip row

```
struct ✓  phrase ✓  burst ✓  specific ✓  nli ✓  swap ✓  perplex ✓
```

`--mono` 11px. Pass: `--confirmed` at 70% opacity — present but recessive, because
seven green ticks should not dominate the screen. Fail: `--oxide` at full opacity, and
clicking it marks the offending span in the draft. Running: the chip fills left to
right.

Status colours ship with a glyph and a label, never colour alone.

---

## C10 — Confidence badge

Appears wherever an address or fact is shown. The six-status vocabulary from
[04](04-ingestion.md):

| Badge | Colour | Glyph |
| --- | --- | --- |
| confirmed | `--confirmed` | ✓ |
| verified | `--confirmed` | ✓ |
| probable | `--caution` | ? |
| unverifiable | `--caution` | ? |
| invalid | `--oxide` | ✕ |
| abstained | `--ink-400` | ⊘ |

Always glyph + word. Never a dot alone, and never a percentage.

---

## C11 — Page surface

The draft's physical object. `--paper`, 520px measure, 48px padding, 1px `--rule` border,
and a **single 1px lift** — `0 1px 0 var(--rule)` — not a blur shadow. One hard
edge reads as paper on a desk; a soft shadow reads as a floating card, which is the
generic treatment.

---

## State matrix

```
                 initial    loading        empty            error           stale
intake           prompt     progress bar   —                parse failed    —
list             —          rows append    filter reason    source down     "refreshing"
draft            —          choreography   —                gate blocked    profile changed
track            —          rows append    nothing sent     —               —
```

### No shimmer

`animate-pulse` skeletons are banned ([15](15-design-language.md)). They pretend to be
content and communicate nothing. Replacements, by case:

| Case | Instead |
| --- | --- |
| list loading | render **known rows immediately**, append the rest. Partial data beats fake data |
| draft generating | the three-phase choreography — it *is* the loading state |
| anything else | the real structure with content omitted, plus a **1px determinate progress line** at the top of the pane |

A determinate line says *working, and this far along*. A shimmer says *something is
here* — which is false.

### Perceived-performance thresholds

| Budget | Treatment |
| --- | --- |
| <100 ms | nothing. No feedback needed |
| 100 ms–1 s | optimistic UI, no spinner. Cut a sentence → gone instantly, undoable |
| 1 s–10 s | determinate progress |
| >10 s | choreography with phase labels |

Optimistic + undo beats pending-state spinners everywhere in this product, because the
10-second outbox delay ([07](07-sending-replies.md)) already gives every destructive
action a real window to reverse in. The architecture handed the design a free undo; use
it.

---

## Responsive

Pane collapse, by width:

| Width | Behaviour |
| --- | --- |
| ≥1440 | all three panes |
| 1100–1440 | navigator → 48px icon rail; evidence rail overlays on focus |
| 768–1100 | single pane; `⌥1/2/3` switches; the connector is replaced by marked states only |
| <768 | **not designed.** Single-column, read-only, legible. Does not break |

Below 1100px the provenance connector cannot be drawn, so the relationship falls back
to synchronised marking. That the fallback exists is why marking and the connector were
specified as two separate channels rather than one.
