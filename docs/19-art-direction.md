# 19 — Art direction

> **Superseded by [BLUEPRINT.md](../BLUEPRINT.md) Parts II–VI.**

> **Type and surface superseded by [20 — The field](20-the-field.md).** The diagnosis
> below is right and still governs. The execution was not: it was still drawn with
> uppercase letterspaced labels, bordered section stacks and 1px rectangles. Doc 20
> replaces the typefaces, the label style, the surface treatment and the connector.
> The colour system and the reasoning here stand.

Supersedes the identity layer of [15](15-design-language.md): metaphor, typography,
colour. Everything structural in that document still stands — reading measure, density by
task, motion rules, the ban list, accessibility.

## Why the first attempt was wrong

Warm paper, ink type, one orange accent, an editorial serif, three panes, keyboard-first.

That is not AI slop. It is worse in a specific way: it is **genre-conformant.** It is the
2024–26 consensus of tasteful software — Linear, Craft, Bear, Mercury, Readwise, Reflect,
Arc, Things, iA Writer. Safe good taste, arrived at by averaging the tools a designer
admires. Nobody screenshots it, because they have seen it.

Distinctiveness does not come from taste. It comes from **finding the visual language the
content already belongs to** — and then using it precisely.

## What this product actually is

Strip the software away and describe the work:

> Someone compiles a file on a company from scattered public sources. They extract what
> is usable, discard what is not, and write one short letter. Another person marks it up —
> cuts a line, queries an unsupported claim — and passes it for sending.

That is not a CRM. It is not a dashboard. **It is a copy desk.**

And two mature professional visual languages exist for exactly those two halves. Both are
centuries old, both are functional rather than decorative, and neither has ever been used
in a SaaS interface:

| Half of the product | Its language |
| --- | --- |
| compile, cite, classify, redact | **the source file** — classification bands, stamps, redaction bars, index tabs |
| cut, query, approve a draft | **proofreader's marks** — margin marks keyed to the text, BS 5261 |

Using them is not a costume. It is recognising that the problem was solved before the
software existed.

### The third element: compression

The most dramatic fact about this product is an asymmetry I had not designed for at all.

**220,000 companies in. Sixty words out.**

The input is a national registry; the output is a short letter. That ratio is the work,
and it is invisible in every interface I have specified so far. It deserves to be the
thing the user sees.

## On "otherworldly"

Honestly: an otherworldly interface would be the wrong answer. This tool is used by
someone anxious about their career, writing to a stranger who might employ them. Neon,
3D, glass and spectacle would read as a toy and cost the product its credibility — which
is the one thing it cannot spend.

The right reading of the ask is **unmistakable**, not sci-fi. A copy desk executed
precisely is arresting *because* no software looks like it, while every element earns its
place by doing a job. That is the kind of stunning that survives being used daily.

---

## Typography

### One foundry, two families, both variable

**Archivo** and **Faustina**, both by Omnibus-Type, both OFL, both variable — and
designed as companions. Choosing a superfamily pairing from one foundry rather than two
admired fonts from two is the difference between a type *system* and a font pile.

| Role | Face | Axis used for real work |
| --- | --- | --- |
| Interface, labels | **Archivo** | `wght` 400–600 |
| **Classification bands, stamps** | **Archivo Expanded** | `wdth` 125 — wide, letterspaced caps |
| **Dense metadata, index tabs** | **Archivo Narrow** | `wdth` 75 — fits in 48px rails |
| The draft, replies | **Faustina** | `opsz`, `wght` 400–500 |
| Facts, sources, scores, typed matter | **Martian Mono** | `wdth` for column fitting |

The **width axis is the idea.** A classification band wants wide letterspaced caps; a
vertical index tab wants narrow. Both come from one family at different widths, so the
interface has a strong formal range without a second typeface. Nothing here is a default
weight of a popular grotesque.

Faustina for the draft, not a sans: the user's job is to judge *writing*. In UI sans a
generated email reads as output. The honest caveat from [15](15-design-language.md)
stands — the email sends as plain text; the composer's typography serves judgment, not
fidelity.

Martian Mono for evidence: slightly condensed, mechanical, unmistakably *typed*. Evidence
should look transcribed, not composed.

---

## Colour

### The accent is the editor's red pen

```css
/* GROUND — a document on a folder, not a page on paper */
--folder:   #D6CCB6;   /* app ground: manila */
--paper:    #FBFAF7;   /* content panes, the draft */
--carbon:   #EFEAE0;   /* sent mail, secondary surfaces */
--rule:     #C4B99F;   /* hairlines on folder */
--rule-pg:  #E4DFD4;   /* hairlines on paper */

/* INK — typewriter black, warm */
--ink:      #171310;   /* 17.7:1 on paper */
--ink-600:  #554E45;   /*  7.9:1 — secondary text */
--ink-400:  #8A8178;   /*  3.7:1 — METADATA ONLY, never body text */

/* PEN — the one accent */
--pen:      #A51C12;   /*  7.3:1 on paper · 4.8:1 on folder */
--pen-wash: #F7DED9;

/* VISUALISATION categorical — charts only, never chrome */
--viz-1:    #A51C12;   --viz-2: #1D5FA8;

/* RECEPTIVITY — sequential, single hue, OKLab L verified monotonic */
--heat-1: #F7DED9;  --heat-2: #E8A79E;  --heat-3: #D1665A;
--heat-4: #A51C12;  --heat-5: #71130C;
```

**Ground is manila, content is paper.** This is the move that makes the identity land.
Previously I had paper-on-paper, which is just two near-whites. A document sitting on a
folder is an image — and the draft page genuinely reads as a physical object on a desk
rather than as a card in a layout.

### Red as annotation, not error

Red is normally untouchable in UI because it means *failure*. On a copy desk it means
**attention** — the editor marks in red. Reclaiming it is the boldest decision here and it
is content-true.

The cost is real and must be paid properly: **failure cannot be signalled by hue**,
because the hue is taken. So it is signalled by three other channels:

| Channel | Example |
| --- | --- |
| **A stamp** | `HELD — NO SOURCE` |
| **A word** | always present, never colour alone |
| **Weight** | `--ink` at 600 against `--ink-600` surroundings |

This is strictly better than colour-coded status anyway — colour-alone state is an
accessibility failure, and giving it up by necessity forced the correct solution.

Validated against both surfaces: viz pair at normal ΔE 28.5, protan 23.2, tritan 28.4;
dark mode (`#E0503C` / `#4E9BE0` on bistre `#15130F`) at ΔE 29.9, deutan 23.2, tritan
35.0. All checks pass.

### Dark mode: the file at night

```css
[data-theme="dark"] {
  --folder: #15130F;   /* bistre-black, not neutral */
  --paper:  #211D18;   /* the page, still lifted */
  --carbon: #1A1713;
  --ink: #F2EDE4;  --ink-600: #A79C8E;  --ink-400: #6E655B;
  --pen: #E0503C;  --pen-wash: #2E1612;
  --viz-1: #E0503C;  --viz-2: #4E9BE0;
}
```

Bistre rather than neutral black: a warm near-black reads as a dim room, a cool one reads
as a screen. The page stays lighter than the folder in both themes — the document is
always on top.

---

## Mechanics

Six, each doing a job. Every one is CSS and SVG — **no images, no textures, no paper
photographs, no coffee stains.** The grammar of a copy desk, never its material. The
moment this becomes skeuomorphic it becomes kitsch, and the line is: *marks and
typography, yes; simulated materials, no.*

### M1 — The classification band

Tier headers are not chips. They are bands — the letterspaced rule that runs across a
document header.

```
══════════════════════════════════════════════════════════════
  S T R O N G   M A T C H                                  6
══════════════════════════════════════════════════════════════

──────────────────────────────────────────────────────────────
  T H I N   E V I D E N C E          not recommended        23
──────────────────────────────────────────────────────────────
```

Archivo Expanded, `wdth` 125, 11px, `0.18em` tracking, double rule above/below for the
recommended tier and a single hairline for the declined one. Visually striking, instantly
hierarchical, and it is how real documents mark status.

### M2 — The margin, holding both sources and marks

This replaces the connector from [17](17-components.md) §C8, and it is a better idea
because it is not an invention: **proofreaders have keyed margin marks to text for five
hundred years.** My hairline connector was a worse reinvention of a solved problem.

One column — the margin — carries *both* the evidence and the marks:

```
  ▌ Saw you moved billing off Stripe to Razorpay in March.   │ ⌐ changelog · 9 Mar
    ─────────────────────────────────────────────────────     │   1 of 300  rare
                                                             │
  ▌ I did the same migration at Jodo last year — the         │ ⌐ affiliation
    webhook replay was the painful part.                     │   2023–25 · overlap
                                                             │
  ▌ Congrats on the Series A.                                │ ⟨?⟩ au query
    ━━━━━━━━━━━━━━━━━━━━━━━━━                                 │   source says $4M seed
```

The mark sits on the text, its key sits in the margin. No connector needed — alignment
*is* the relationship, which also means it survives below 1100px where a drawn line
cannot ([17](17-components.md) §responsive).

### M3 — Proofreader's marks as the edit vocabulary

The user's job on the draft screen is literally proofreading. Use the vocabulary that
exists.

| Action | In text | In margin | Standard mark |
| --- | --- | --- | --- |
| `x` cut sentence | strikethrough | **dele** loop `ℓ` | BS 5261 delete |
| `e` edit | struck, replacement shown | the new text, as a proofreader writes it | substitution |
| `r` regenerate | — | circled `r` | ringed = instruction, not copy |
| ⇧`R` other fact | — | circled `r` + fact key | |
| undo a cut | dotted underline | **stet** | "let it stand" |
| NLI gate failure | wavy underline | **⟨?⟩ au query** | author query |

The author query is the one that is almost too apt. When the entailment gate catches
*"congrats on the Series A"* against a `$4M seed` fact, the correct response is precisely
what a copy editor writes: a ringed question mark in the margin, meaning *author, is this
right?* The system is not refusing — it is **querying the author**, which is the honest
relationship between a tool and the person whose name goes on the letter.

### M4 — The stamp

The one expressive moment, and it is the moment of commitment.

```
          ┌───────────────────────┐
          │  P A S S E D   F O R  │
          │      S E N D I N G    │      0.6° rotation
          │   06 DEC 26 · 14:22   │      --pen, 1.5px rule box
          └───────────────────────┘      Archivo Expanded, 0.2em
```

On approve, it strikes onto the page: 90 ms scale from 1.04 → 1.0 with a 40 ms opacity
rise. Not a slide, not a fade — an **impression.** It is the only animation in the product
with any force, and it marks the only irreversible-ish action
([07](07-sending-replies.md) gives it a 10-second window).

Blocked drafts get `H E L D` with the reason set beneath in Martian Mono. Gate results
are a composite stamp rather than seven green ticks, which keeps the passing state
recessive.

### M5 — Redaction, native rather than clever

The swap test ([16](16-screens.md) §S4) is already a redaction mechanic. In this identity
it stops being a clever trick and becomes the obvious thing: **a redacted copy is what a
declassified document looks like.**

Solid `--ink` bars, exact text metrics, no reflow ([17](17-components.md) §C7). A generic
draft under redaction looks like a mostly-readable page; a specific one looks like a
censored file. The comparison is self-evident, and now it is also *literate* — the user
recognises the image.

### M6 — Carbon copies

Sent mail renders on `--carbon` at reduced contrast, offset 2px, stacked in the track
view. A sent letter is a carbon — a record, not a live document. It costs two CSS
properties and it makes the track screen read as a file of what was sent rather than a
funnel of leads.

---

## The compression, made visible

### On first run, once

```
      220,347   DPIIT-recognised startups
          │
      ┌───┴───  1,284   in your sectors
      │
      ├───────    312   active · reachable · in motion
      │
      ├───────     24   enough evidence to write honestly
      │
      └───────      1   letter
```

Hairline rules, Martian Mono, no animation. Shown once, after the first list is built.

This is the honest version of a hero moment: not a claim about the product, but the
actual shape of the work done on the user's behalf. It also sets up the Don't-Send gate
before it ever fires — the user has already seen that 288 companies were dropped for want
of evidence, so a refusal later reads as consistency rather than failure.

### On every draft, permanently

```
  61 words · 8 of 22 facts · 4 sources · 1,412 words read
```

A single line of Martian Mono at the page foot. It is the provenance ratio, it is
different for every draft, and no competitor can print it because no competitor tracks
what it read.

---

## What this replaces

| Previously | Now |
| --- | --- |
| Schibsted / Newsreader / Commit Mono | Archivo (+ Expanded, Narrow) / Faustina / Martian Mono |
| warm paper ground, `#FAF8F4` | **manila folder** ground, paper content panes |
| orange accent `#C2410C` | **editor's red pen** `#A51C12` |
| tier chips | **classification bands** |
| drawn hairline connector | **margin marks keyed by alignment** |
| ✓ / ✕ gate chips | **composite stamp** |
| "approve" button state | **`PASSED FOR SENDING`** impression |
| generic status colours | stamp + word + weight; hue reserved for annotation |

Unchanged from [15](15-design-language.md) and [17](17-components.md), because it was
structural rather than stylistic: the 520px reading measure driving the grid, density by
task, the three reasons for motion, the no-shimmer policy, the determinate progress line,
no percentages, the anti-slop ban list, and every accessibility rule.

## The risk, stated

This identity fails if it becomes a costume. The failure mode is specific and
foreseeable: textured paper backgrounds, a serif logo with a flourish, rubber-stamp PNGs,
drop shadows pretending to be card stock, a cursive "signature" font.

The discipline that prevents it: **every element must be doing a job that the plain
version also has to do.** The classification band is a tier header. The stamp is an
approval state. The margin mark is an edit affordance. The redaction is a metric. Remove
the identity and each one still has to exist — which is the test for whether a visual
decision is design or decoration.

A second risk worth naming: red as the primary accent is unusual enough that it will read
as "error" to some users for the first few minutes. The mitigation is that failure always
carries a word and a stamp, so the ambiguity resolves on first encounter rather than
persisting.
