# InReach landing: design plan

Sample one of the marketing site, then the app workflow in the same language.

## What we take from Mapped, and what we refuse

Studied from `reference/mapped/` (shots, tokens, motion, signature CSS). Technique only;
no copy, brand or assets.

| Taken (technique) | Refused (identity) |
|---|---|
| sky as one layered gradient, clouds painted once and drifted by CSS | their royal-blue `#0032ff`, EB Garamond, school-logo marquee |
| the product shown working, not described | a 2.9 MB video: ours is live DOM you can hover |
| sticky scroll player: three steps, one stage | "AI-Powered" as the headline: the word never appears in our headings |
| glass rim built from two pseudo-elements | the globe + "20,000+": we show what we *drop*, not how much we hold |
| day sky at the top, a different sky at the close | their night close: ours is golden hour |

## Visual thesis

**Clear sky, clear sourcing.** Glass is not decoration here; it is the claim. Every
letter sits on glass and you can see through it to what it was built from. That gives
the glass a job, which is the answer to the old ban in docs 15/19 ("glassmorphism,
zero information value"). The user asked for glassy sky blue; this is how it earns its
place.

The one memorable moment: **the sentence that proves itself.** In the hero, a real-looking
letter binds itself line by line: each claim lights, a hairline draws to its source, and
the one claim with no source ("Congrats on the Series A") is caught, queried in amber, and
rewritten to what the source actually says. Then eight checks read it and it is passed
for sending. Same title as the launch film.

## Type: three registers, three kinds of truth

| Role | Face | Why |
|---|---|---|
| Headlines and the letter | **Source Serif 4** (opsz 60 for display) | the app already sets drafts in it, so the site speaks in the voice of the letter |
| Interface and body | **Schibsted Grotesk** 400/500/600 | more character than Inter at UI sizes; not a genre default |
| Evidence: sources, dates, counts | **IBM Plex Mono** 400/500 | facts look transcribed, not composed |

## Colour: six, each with one job

| Token | Hex | Job |
|---|---|---|
| `--zenith` | `#1D63D6` | top of the sky; the binding colour (underline, thread, active source) |
| `--sky` | `#5AAAF6` | the middle of the sky, glass tints |
| `--horizon` | `#CDE8FF` | haze where sky meets page |
| `--mist` | `#F4F9FF` | page ground, never pure white |
| `--ink` | `#0B1A2E` | text, the primary button |
| `--sun` | `#E8892B` | the only warm colour: a sentence without a source, and the closing golden hour |

## Sections

1. **Nav**: floating glass pill. Mark is the brief from doc 18: a rule with a terminal dot, a citation.
2. **Hero**: a raymarched cloud sea under a deep morning sky (the 2D painted clouds stay as the instant fallback). Left-aligned serif headline (not centred), sub and two actions on the right baseline. Below, the live letter in a glass window rising out of the cloud bank.
3. **Sources**: four public sources and what each gives us. "Nothing from LinkedIn." No logos.
4. **The film**: the 81-second narrated cut in a glass frame, with a silent teaser loop, captions on by default, and seven chapter markers. "Watch the film" in the hero scrolls to it and starts at 0:00 with sound.
5. **How it works**: sticky scroll player. Résumé read in place → founders ranked with reasons → read, approve, send from your own inbox.
6. **The field**: "2.2 lakh startups in. One letter out." A pinned night section: 23,000 points placed by city and corridor make India's shape (no border drawn). Scroll cuts them to 1,284, 312, 24, then threads of evidence converge on one point in Bengaluru, which rises into the sample letter. Counts in Indian grouping, labelled illustrative.
7. **Checks**: eight checks in plain questions, plus a live redaction test: a generic letter survives redaction, a specific one does not.
8. **Principle + early access**: "Forty careful letters will do more for you than a thousand careless ones." Early access is written as five letter lines, each tagged with what it rests on. No invented pricing.
9. **FAQ**: editorial two-column, a sticky side note with a link to the source.
10. **Close**: the same cloud sea after sunset: a gold horizon band, backlit cumulus, one action, the footer on a dark ground.

## Motion: only where it explains

Binding (hero), the field's narrowing, the scroll player, redaction, button press, and
the film frame opening toward you. Headings rise by masked line (SplitText); content
reveals are short and fire once. Lenis smooths the scroll and drives ScrollTrigger.
`prefers-reduced-motion` turns all of it off: every final state is shown statically,
the skies render a single frame, the teaser does not autoplay, and the field shows its
finished frame (the one point, its letter, every count lit).

## Architecture

Vite, no framework. `src/main.js` starts motion (GSAP + Lenis), the page logic and the
film, then lazy-loads three.js for the two skies (`sky.js`) and the field (`field.js`),
so the first paint carries about 60 kB of gzipped script and three.js (131 kB) follows.
The sky is one fullscreen fragment shader: an off-axis frustum puts the horizon where
the layout needs it, clouds are raymarched through a tiling noise volume built in a
worker, and a per-channel soft knee keeps the designed blues from drifting violet.
Each scene renders only while on screen and drops resolution tiers if frames run long.
Without WebGL, the painted 2D clouds and a static field remain.

## The pages around the landing

One body, four kinds of page. Sign in and early access stand on the live day sky
with a single glass card; the legal pages open on a band of the same sky and then
become a document you can read, with the contents list following you down the page.
All share one head, nav and footer through a small Vite plugin (`vite.config.js`),
and `src/page.js` is their whole script: an entrance, the nav, the two forms, the
contents list and the sky.

- **Sign in** says what the product does: a one-time link, fifteen minutes, no
  password, fourteen-day sessions (`api/margin/account/auth.py`).
- **The forms send nothing.** They are the design of the two flows, with their
  error, sent and back states. Sign-in posts to `POST /auth/magic-link` in the
  product; early access has no endpoint yet.
- **The legal pages are rendered from `docs/legal/*.md` at build time**, so there
  is never a second copy to drift. The operator's blanks are shown as amber chips,
  and every page says no lawyer has read it yet.

The product itself (`web/`) wears the same skin: the site's palette, type and mark,
the sky as its ground and one glass panel to work in (BLUEPRINT §3.3).

## Voice (from doc 18)

No exclamation marks, no emoji, no marketing verbs, numbers over adjectives, "we" for
the system and "you" for the reader. "Checks", not gates. "People", not leads. "Facts",
not data points. The word "AI" stays out of every heading.

## Honesty

No logos, testimonials, customer counts or prices. The page shows no names: the
sample letter's recipient is described by role, sector and city, with a visible
"name withheld" chip and a blank where the name would be. The facts are samples, and
the brands inside them (Stripe, Razorpay) are part of the facts. The field's counts
are labelled illustrative. The app's story data uses invented companies on reserved
`.example` domains.

The film follows the same rule: it was re-rendered with every person, company, domain
and address shown as a blank, in the app's screens and in the scenes drawn over them.
It also wears this sky: its screens were re-captured from the re-skinned app, and the
scenes drawn over them use the same tokens, glass, fonts and mark as the site and the app.
