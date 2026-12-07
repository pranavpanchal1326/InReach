# 20 — The field

> **Superseded by [BLUEPRINT.md](../BLUEPRINT.md).** The typefaces and the curve
> language here were the wrong correction: measured against Linear, Attio, Stripe
> and Geist, this product was using two sans families, six weights, two chromatic
> accents and six bespoke visual devices where those systems use one, two, one and
> none. The WebGL notes below survive, demoted to screen S7. Everything else is
> replaced by the blueprint's Parts II–VI.

Supersedes the **type and surface** layer of [19](19-art-direction.md). Doc 19's
diagnosis still stands and its reasoning is why this document exists. What it
got wrong was the execution: the identity it specified was still drawn almost
entirely with uppercase letterspaced labels, bordered section stacks and 1px
rectangles — the three patterns that make generated interfaces recognisable at
a glance, regardless of palette.

## What the audit found

Run against `prototype/draft-review.html` as doc 19 left it:

| pattern | before | after |
|---|---|---|
| uppercase letterspaced labels | 5 | 0 |
| bordered section stack | 2 | 1 (header rule only) |
| curve / arc geometry | 2 | 25 |
| hairline rectangles | 9 | 1 |

The first row is the important one. `RECIPIENT`, `EVIDENCE`, `CHECKS`,
`ONLY FOR THEM` — small caps at 9px with 0.19em tracking — is the single most
overused device in generated UI. It is not a style; it is a tell. There is now
exactly one label style in the system, specified below.

## Type

Three families, none of them the current defaults of the genre.

| role | family | why |
|---|---|---|
| prose — the letter itself | **Gambetta** (Fontshare) | high-contrast, calligraphic, with real curve in the bowls. Carries a letter at 26px on a dark ground. Almost unused in software. |
| interface | **Cabinet Grotesk** (Fontshare) | squarer and more opinionated than the neutral grotesques; holds up at 12–15px without becoming Inter. |
| data | **Azeret Mono** (Google) | geometric, slightly narrow, legible at 9px where most monos smear. |

Switzer, Instrument Serif and Martian Mono are retired. Instrument Serif in
particular has become the default "tasteful serif" of the period — using it is
the same mistake doc 19 was written to correct, one level down.

**The one label style.** Lowercase Gambetta at 15px in `--slate`, preceded by a
9px quarter-arc tick, with an optional right-aligned mono count. No tracking, no
capitals, no containing box. `evidence · 8 of 22 bound`. It reads as a margin
note, which is what it is.

## Curve

The product's whole claim is that a sentence is *bound* to a fact. A binding is
a relation between two things, and a straight 1px rule is the weakest possible
way to draw one. Everything that expresses a relation is now a curve:

- the active-line mark is a proofreader's bracket, not a bar
- the connector from the live sentence into the field is a cubic bezier that
  crosses the column boundary
- evidence leaders are vertical-first S-curves from label to node
- the 90-day signal is a monotone spline with event glyphs on it, not bars
- the redaction measure is a filled curve with a travelling dot, not a segmented
  progress bar
- the approval stamp is curved type on an SVG `textPath` inside an ellipse, set
  down beside the signature the way a stamp actually lands on a letter

Radii: controls are 22px (fully rounded), not the 2px that reads as
"component library default".

## The field — WebGL, and why it is not decoration

The right column is a `three.js` scene showing the actual match space.

**What it encodes.** 1,750 points standing for the 220,347 rows in the
candidate table, laid out as seven gaussian lobes over a thin uniform ground —
the shape a real dimensionality reduction produces, not an even haze. A handful
are lit: facts that were retrieved and **not** used. The bright centre node is
the recipient. Four nodes around her are the facts bound into this letter, the
vermillion one being the fact that failed the NLI gate. Curved filaments
(`CatmullRomCurve3` → thin `TubeGeometry`, additive, glow + core pair) are the
bindings; selecting a sentence lights its filament, its node and its leader.

**Why this is honest.** The backend already computes these embeddings for
retrieval ([05](05-matching-ranking.md)). The picture is a projection of data
that exists, not a generated texture standing in for one. That is the whole
difference between a visualisation and a background.

**Rules learned building it.**

- *Never additively blend the cloud.* 2,600 soft points at additive blending
  accumulate into a milky nebula — lens-flare slop. The cloud is normal-blended;
  only nodes and filaments are additive.
- *Nodes are meshes, not sprites.* A gaussian point sprite at any usable size
  blooms. `CircleGeometry` + a thin `RingGeometry` gives a precise disc with a
  curved halo. This is a diagram, not a sky.
- *Scale the constellation to the column.* The first build placed nodes at
  ±3.25 world units in a frame 2.24 units wide, so every endpoint was
  off-screen and the filaments read as random swooshes.
- *Labels get fixed slots, not projected positions.* Four slots, assigned by the
  quadrant of their node so nothing reorders as the field turns, with a leader
  curve carrying the eye to the node. Projected-position labels collide with
  each other and fall through the scrim onto the panel below.
- *Keep the constellation strictly below the label band.* Node discs drawn over
  9px mono is unreadable at any opacity.

**Budget.** One `WebGLRenderer`, pixel ratio capped at 2, 1,750 points in a
single draw call, 9 small meshes, 8 tubes at 80 segments. No post-processing, no
bloom pass — the glow is two coaxial tubes. Rotation is ±0.12rad with pointer
parallax; `prefers-reduced-motion` kills all CSS transition, and the scene
should be frozen on the same query before this ships.

## Surface

No section boxes. The right column divides by a single gradient scrim, not by
borders — the field fades into solid ground and the panel sits on it. The letter
column keeps one hairline under the header and one gradient rule above the
ratio line. That is every rule in the screen.

## Layout floor

`min-width: 1180px` with horizontal scroll below it. At 751px the three-column
shell collapses to a 261px letter column, which is not a responsive layout but a
broken one. This is a dense desktop tool; it has a floor and scrolls rather than
degrades.

## Still open

- The scene is not frozen under `prefers-reduced-motion` yet (CSS is).
- No WebGL fallback: if the context fails the column should fall back to the
  flat evidence list from [17](17-components.md) C4. Not implemented.
- Node layout is hand-placed for four facts. Six or more needs a real 2D
  layout pass with collision relaxation.
- Contrast of `--dim` (#798A98, 4.8:1) is above AA but every value carried in it
  is metadata; nothing readable depends on it alone.
