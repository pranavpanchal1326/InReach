# M7 — Review interface: exit report

> **M7 · Review interface** — 10 drafts reviewed end to end by a person who
> did not build it · S2 virtualised, S4, the keymap registry, the command
> palette
>
> — BLUEPRINT.md §10.2, quoted whole

**Verdict: the second clause passes in all four parts. The first is unrun, and
it is the one that matters.** "10 drafts reviewed end to end by a person who
did not build it" is a user test. Nobody outside this repository has opened
these screens. Nothing in this report is a substitute for that, and the
substitutions available — a test that drives the review loop, a screenshot a
reviewer could look at — are evidence that the loop *runs*, not evidence that
it is reviewable by someone who has never seen it. §10.2's own instruction is
to name the unmet clause verbatim rather than quietly replace it, so it is
named here and carried into `docs/00-open-gaps.md`.

What did ship: the four named artefacts, **all five rules of §6.6's CI design
gate now running** (three of them were blocked on this milestone and each had
a tripwire in `web/scripts/gate.mjs`), 51 frontend tests, and S5 — which
§10.3 lists under "ships specified but not built".

Three things up front.

1. **The token file moved, and that was overdue.** §6.2 names
   `src/tokens/tokens.css` as "the only file with literal values" and §6.6's
   rule 1 bans colour literals "outside tokens/tokens.css". Until M7 the file
   lived in `prototype/`, because there was no `src/`. It is now at
   `web/src/tokens/tokens.css` and `prototype/tokens.css` is an `@import` of
   it — one file, two readers, no copy. `contrast.mjs` and `tokens_doc.mjs`
   follow it; the stylelint exemption already matched `**/tokens.css`.
2. **Three gate rules went from `blocked` to green in one milestone, and each
   is narrower than its one-line description.** Rule 2 runs axe in jsdom,
   which has no layout; rule 4 measures transfer size and three of §6.4's
   eight rows; rule 5 diffs per-platform baselines. Every one of those limits
   is printed by the thing that enforces it. §2 below is that list.
3. **Four defects were found by the gate rules themselves within minutes of
   their first run** — which is the argument for the tripwires, made
   concretely.

| Found | Severity | Where |
| --- | --- | --- |
| Four of eight gate labels on the wrong gate; G3 and G4 drawn as verdicts when §8.10 measured them *inverted* | **telemetry known to point the wrong way, rendered as a pass or a fail** | §4 |
| The list row's trailing column pushed the signal strip and the address off the right edge | the receptivity differentiator, invisible | §3 |
| Two unlabelled `<aside>` landmarks — axe `landmark-unique` | a screen reader cannot tell navigation from filters | §2 |
| `devices['Desktop Chrome']` silently overrode the configured viewport | every baseline recorded 160px narrower than the design | §2 |
| Rule 1 could not see `transform: translateY(6px)` at all | a spacing value outside the gate's reach | §3 |
| Rule 1 began failing on minified build output the moment rule 4 built it | the gate linting its own artefact | §2 |

---

## 1. What was built

| Module | Owns |
| --- | --- |
| `web/src/tokens/tokens.css` | the token layer, moved here from `prototype/` (§6.2) |
| `web/src/lib/keyboard/registry.ts` | §6.3's registry: scopes, the reserved keys, the text-field rule |
| `web/src/lib/keyboard/useKeymap.tsx` | the one `keydown` listener, `useKeymap`, `useEscape`, `useBindings` |
| `web/src/lib/api/{schema,client}.ts` | the response types and one fetch wrapper (cookies, RFC 9457, idempotency, drift) |
| `web/src/screens/s2-list/` | S2: `flatten.ts` (tiers as one item stream) and `ListScreen.tsx` |
| `web/src/screens/s4-review/` | S4: `segments.ts` (bound spans, the swap-test count), `ReviewScreen.tsx`, `QueueScreen.tsx` |
| `web/src/screens/s5-outbox/` | S5: what left, and the `uncertain` rows only a person can resolve |
| `web/src/components/` | the sidebar, the status bar, the cmdk palette, the toast, four atoms |
| `web/src/stories/` | fixtures and the story harness both gates iterate |
| `web/scripts/budgets.mjs` | rule 4 |
| `web/visual/`, `playwright.config.ts` | rule 5 |

**S2 is virtualised, and the claim is tested at the real number.** §5.2 says
"220,347 rows must scroll at 60 fps". A frame rate needs a compositor and
jsdom has none, so `tests/s2-virtual.test.tsx` asserts the property that makes
the frame rate possible instead: a list of 220,347 candidates renders fewer
than eighty DOM rows. `scripts/budgets.mjs` prints the frame-rate row as
unmeasured and points at that test rather than claiming it is the same
measurement.

**The keymap registry is where §6.3's rules are enforced, not described.**

| §6.3 says | What enforces it |
| --- | --- |
| a scope is pushed on mount and popped on unmount | `useKeymap`'s effect returns `registry.push`'s disposer |
| the topmost scope wins | `resolve` walks the stack backwards |
| nothing fires in a text field unless the binding carries a modifier | `isTextEntry` plus `modified` in `dispatch` |
| `⌘K` and `Esc` are global and cannot be shadowed | `push` **throws** when a scope binds one |
| every binding appears in the status bar or the palette | a binding is `{ label, run }`; `push` throws on an empty label, and both surfaces render `registry.visible()` |

The last two are the ones worth the extra code. A reserved key that merely
loses a race holds until somebody reorders two components; a reserved key that
throws cannot be shadowed by accident. And a bare `() => {}` — which is what
§6.3's own sketch writes — cannot be rendered in a status bar, so the label is
required and `tests/keymap.test.ts` asserts every reachable binding has one.

**Escape is a stack, not a binding.** What it dismisses depends on what is
open, but a component that bound it would be shadowing it. The provider owns
the key and `useEscape` contributes a dismissal.

## 2. The three rules that were blocked, and what each actually checks

### Rule 2 — axe-core on every screen story

`tests/a11y.test.tsx` renders all four stories through the real route tree and
traverses each with axe. Zero violations.

**jsdom has no layout, so `color-contrast`, `color-contrast-enhanced`,
`target-size` and `scrollable-region-focusable` cannot run** — axe reports
them `incomplete`, not `passed`. They are disabled explicitly, by name, with
the reason: contrast is rule 3, which measures every token pair
arithmetically and is strictly stronger than axe sampling whatever pairs are
on screen; geometry is rule 5, which renders the same stories in Chromium.
Everything axe can decide without a layout engine runs, and that covers all of
§6.5's checklist.

It found a real violation on its first run: the shell's `<aside>` and S2's
tier rail are both `complementary` landmarks and neither was labelled, so a
screen reader navigating by landmark sees two identical entries. Both now
carry an `aria-label`.

§6.5's list, item by item: the letter is `<p>` elements in a labelled region
(`role="listbox"`, each line an `option`); the active line is announced via
`aria-activedescendant` and `tests/s4-review.test.tsx` asserts `j` and `k`
move it; evidence rows are `<button>`s in a `<ul>` labelled with the fact and
the sentence it supports; the redaction toggle announces "Redaction on. 12 of
61 words survive."; status pills carry `role="status"` where they change.

**S2 is the one place the checklist is met differently.** Its rows are
`<button>`s in a plain container with a live region, not a `listbox`, because
the tier headers carry a fold control and a `listbox` whose children include a
button fails `aria-required-children`. The obligation — a screen reader
follows `j` — is met by announcing "2 of 24. Strong match. Aditi Rao. …".

### Rule 4 — the budgets

`web/scripts/budgets.mjs`. §6.6 names `size-limit`; this is not it, and the
reason is in the script's header: `size-limit`'s useful preset pulls Puppeteer
to measure time-to-interactive, and its byte mode would need a second
description of which chunks the initial route loads — which Vite already
writes into `dist/.vite/manifest.json`. The script walks the entry chunk's
**static** imports (`dynamicImports` deliberately not followed: those are the
lazy screens) and gzips them.

| §6.4 | Budget | Measured |
| --- | --- | --- |
| JS transferred, initial route | ≤ 180 kB gzip | **143.1 kB** |
| CSS transferred | ≤ 24 kB gzip | **4.2 kB** |
| Fonts | 3 families, `woff2`, `swap` | **3, swap on every request, serif route-scoped** |
| LCP ≤ 1.6 s · INP ≤ 120 ms · CLS ≤ 0.02 · 60 fps at 220k · 16 ms selection | — | **unmeasured, each with its reason printed** |

The font row is checked as far as it is ours: the families and `display=swap`
in `index.html` and in the route that loads the serif, and that §6.4's "the
serif is loaded on the review route only" is true — `src/lib/format/fonts.ts`
appends it from S4's mount, so the list route never requests it. **The bytes
are not measured.** They come from `fonts.gstatic.com`, which serves a
different subset per browser; a figure measured in CI would be CI's figure.
Self-hosting the three families is the open gap that would close both that row
and rule 5's network dependency.

### Rule 5 — the visual diff

Eight screenshots: four stories, light and dark, 1440×900, Chromium. Four
decisions make it a gate rather than a source of noise, and each is in
`playwright.config.ts`: baselines are per platform (`{platform}` in
`snapshotPathTemplate`), the clock is frozen at `2026-03-10T12:00:00Z` so
"9mo ago" does not drift out of its own baseline, `document.fonts.ready` is
awaited so no screenshot catches the fallback stack, and it runs against
`vite preview` rather than the dev server because the gate's subject is what
ships. The spec also asserts the page logged no console errors — a story that
threw and caught photographs identically to one that did not.

**One shared baseline would be better than per-platform ones**, generated
inside the pinned `mcr.microsoft.com/playwright` image, which is also what CI
would use. That is a Docker dependency this repository does not otherwise
have; it is in `docs/00-open-gaps.md` rather than half-done.

The first run exposed two things. `devices['Desktop Chrome']` carries its own
1280×720 viewport and the project-level spread silently overrode the
configured 1440×900 — every baseline was recorded 160 px narrower than the
design, which is how the row-overflow defect in §3 was visible at all. And
rule 1 started failing the moment rule 4 built the app, because the gate's
glob is `web/**/*.css` and minified output fails `length-zero-no-unit` on a
value the source never wrote. `web/dist/**` is now in `ignoreFiles`: linting
generated bytes says nothing about the design system.

## 3. The screens, and where they depart from docs/16

**The departures are listed because a screen that quietly differs from its
specification makes the specification useless.**

| docs/16 | What shipped | Why |
| --- | --- | --- |
| `STRONG MATCH · 6` | `Strong match · 6` | §3.8 bans `text-transform: uppercase` and rule 1 enforces it. Writing the capitals into the string would be the same decision smuggled past the gate as content. |
| `enter` opens the profile | `Enter` opens the row's draft, or says to press `d` | S3 is not in M7. A key bound to a screen that does not exist is worse than a key bound to the next real step. |
| `x` dismisses — "a training label, not a hide" | not bound | No route records such a label. A key that threw the label away while looking like it stored it is the worst of the three options. |
| 24px status bar | 30px | `prototype/draft-review.html` resolved it to 30 when the bar was drawn with `--text-sm` in it; 24 clips the key caps. The prototype is the design record rule 5 diffs against. |
| stage filter chip | absent | `margin/listing.py` says why: there is no stage column, and the funding facts that would stand in for one are dated events rather than a state. |

**`GET /list` is a new route, added to the contract rather than improvised in
the frontend.** Appendix C had `GET /queue?state=review` and
`GET /person/{id}` and nothing in between; S2 is neither. It reads `fuse()`
rather than the stored score columns, because §7.7 is explicit that an
abstention is stored as 0.0 and "the one place it matters — the tier a user
sees — reads `fuse()` and not the column". A tier computed from the columns
would divide by three where `fuse()` renormalises, and a company whose
technology this corpus does not know would be tiered as though it had been
measured and found wanting.

**The declined tier is drawn even when no row of it is on the page.** Its
count comes from the response, so folding it or virtualising past it cannot
change the number — docs/16's signature interaction is that 23 visible
rejections are what make 6 recommendations feel earned.

**The row overflowed, and the visual baseline is what showed it.** A grid
item's `min-width` is `auto`, so `grid-template-columns: 1fr auto` let a long
reason line widen the first column past the container and push the signal
strip and the address off the right edge. It is `minmax(0, 1fr) auto` now.
Nothing in the type system, the unit tests or axe would have caught it; it is
exactly the class of defect rule 5 exists for.

**Rule 1 could not see a spacing value.** The prototype's toast rose with
`transform: translateY(6px)`, and `transform` is not in the rule's property
list. Rewritten as `translate`, it came under the gate — and 6px turned out to
be `--s-3` exactly. The off-scale value was never there; the gate just could
not see the declaration. The lesson is the scope note's, not the value's: rule
1 covers `margin/padding/gap/inset/translate` and radius, and `transform` is a
hole in it.

## 4. S4, and the four labels that were on the wrong gate

The review screen reads everything from `GET /draft/{id}`: the bound spans
from `provenance_map`, the checks from `gate_result`, the "only for them"
meter from G7's score, "1 considered, not used" from the stored selection with
its `dropped_for`.

**The first version of the gate-label map had four of eight labels on the
wrong gate, and two of those were worse than wrong.** The real order is
`gates.GATE_ORDER` — G1 structural, G2 phrase blocklist, G5 fact currency, G6
NLI entailment, G7 swap test, G8 perplexity — with **G3 and G4 as telemetry**.
The map called G3 "Specificity", G4 "NLI entailment" and G6 "Perplexity". Two
consequences:

- a draft rejected by the entailment gate would have been labelled as having
  failed specificity, which is a different complaint with a different fix;
- **G3 and G4 would have been drawn beside G6 with a pass or a fail.** §8.10
  measured their AUC at 0.393 and 0.319 — inverted, worse than a coin — which
  is exactly why §7.9 computes them and never lets them decide anything. A
  screen that rendered them as verdicts would be presenting a number known to
  point the wrong way as a reason to reject a letter.

They are labelled `· telemetry` now and never styled as a pass or a fail, and
`tests/s4-review.test.tsx` asserts both.

**`segments.ts` merges overlapping bindings rather than nesting them, and
drops a span that does not fit the text.** `compose.parse` already refuses
overlapping spans at generation, so the merge is for the bindings that
overlap after a regeneration; the drop is for the case that must never render
— offsets that no longer match the sentence mean the text was rewritten and
the provenance was not, and painting the hairline anyway would attribute a
claim to a source that does not support it. Dropped spans are counted and the
sheet footer says so.

**The redaction test counts words, not characters**, because §6.5 reads the
number aloud and because a character count rewards long words. What survives
is the generic remainder — in the fixture, the unsourced "Congrats on the
Series A" stays fully legible when every bound span is blacked out, and that
it is legible is the finding, not a bug.

**`x` marks a line; `r` acts on the mark.** There is no route that removes a
sentence, so a cut that pretended to edit the stored draft would be a lie
about where the text comes from. Regenerating a marked line sends its
`ordinal`, which is what `RegenerateRequest.ordinal` exists for. `e` says
plainly that editing a sentence in place is not in M7.

**Approval's 409 is rendered as a prompt.** §5.0 asks for the mailbox at the
moment it is needed; `POST /approve` refuses with "Nothing to send it with"
and three reasons a caller can act on. The screen shows that sentence. It is
the product working, not failing.

## 5. The API client, and the one place §6.1 is departed from

§6.1 is emphatic: the client is generated from the OpenAPI contract, because
"hand-written Zod would be a second source of truth that drifts silently".
`src/lib/api/schema.ts` is hand-written, and its header says why.

**Generating these types today would produce `unknown`.** Every route returns
`fastapi.responses.JSONResponse` with no `response_model` — deliberately: the
bodies are assembled as dicts in `listing.py`, `generate/store.py` and
`deliver/outbox.py`, and `read_draft`'s docstring explains that
`eval/e3_golden.py` diffs the same dict. FastAPI therefore publishes those
operations with no response schema, `openapi-typescript` emits an empty object
for each, and a generated client would type every field `unknown`. A generator
that produces nothing is not a source of truth; it is a build step that looks
like one.

**So the contract is named once and read from both sides.**
`src/lib/api/contract.json` lists the top-level keys each screen reads, per
route. `expect()` reads that file and throws naming the route and the missing
key, so a backend rename is one legible error rather than a blank screen. And
`api/tests/test_m7_contract.py` reads the same file, drives all six routes
against the real application in one signed-in session, and asserts the live
responses carry those keys — so the rename fails the api suite before a
reviewer ever meets the error. It also asserts that every route named in the
contract is one it actually fetched, because a contract test that passes by
not looking is worse than none.

A third reader is `tests/contract.test.ts`, which asserts the **story
fixtures** carry the same keys. The fixtures are what rules 2 and 5 render, so
a fixture that had drifted from the real response shape would make axe and the
visual baselines pass about a screen that cannot exist.

Neither check reaches the *type* of a value or any nested field: `tiers` being
present says nothing about it being a mapping of counts. That is the honest
limit. What would remove the exception — `response_model=` on the eleven
routes the frontend reads, and `openapi-typescript` in the same CI step — is
in `docs/00-open-gaps.md`.

## 6. S5, which §10.3 said would not be built

It is built, roughly, and the part docs/16 says must work is the part that
does: **`uncertain`**. §9.3's dashboard number 6 is that it must be zero and
§7.10 never retries such a row automatically, so the only way one leaves is a
human verdict through `POST /outbox/{id}/adjudicate`. That is the screen's
banner, not a cell in a table — a number that must be zero, shown as one state
among seven, is a number nobody looks at.

## 7. What is not built

| Not built | Why |
| --- | --- |
| **10 drafts reviewed by a person who did not build it** | No such person. The clause is unmet, not substituted. |
| S1 intake, S3 profile, S6 forensics, S7 field, S8 settings | §10.3's list. S0's connect flow is reachable only as the 409 prompt S4 renders. |
| Editing a sentence in place (`e`) | No route replaces a sentence; the key says so. |
| The dismissal training label (`x` in S2) | No route records it. |
| A generated API client | §5. Its two substitutes are a runtime key check and a contract test, not a type. |
| Self-hosted fonts | §2, rule 4. |
| Mobile | docs/16: "does not break. Not designed." Nothing here changes that, and the shell has a 1120px floor. |

## 8. Evidence

```
web
  npm run typecheck        tsc, strict, noUncheckedIndexedAccess
  npm test                 58 tests, 8 files
  node scripts/gate.mjs    5 of 5 rules enforced; 1 extra check beyond §6.6
```

| Rule | Status |
| --- | --- |
| 1 stylelint | PASS — no colour literals, off-scale spacing, off-token radius, uppercase or positive tracking outside `tokens.css` |
| 2 a11y | PASS — every screen story traversed by axe-core, zero violations |
| 3 contrast | PASS — 64 enforced token pairs meet §3.9's floor (24 advisory, both themes) |
| 4 budgets | PASS — 3 of §6.4's 8 rows enforced; 5 need a browser |
| 5 visual | PASS — 8 screenshots diffed against committed baselines, per platform, 16 images in all |
| + tokens | PASS — Appendix A lists all 69 tokens, and no others |

The baselines are committed under `web/visual/baselines/<project>/`, two sets
of eight: `-win32`, recorded here, and `-linux`, recorded inside
`mcr.microsoft.com/playwright:v1.65.2-noble` — the same image the design-gate
job now runs in, pinned to the same version `package.json` depends on, with a
step that fails the job if those two ever disagree. Every one of the sixteen
was looked at before being committed. A baseline recorded without being read
defends nothing, and both defects rule 5 has caught were caught that way:
the row overflow in §3, by reading the first set, and the one below, by
reading the Linux set.

**The review queue was drawing a telemetry statistic as a refusal.** Its Gate
column rendered `failed_gate` as a red pill, and the story fixture set it to
`G4` — so the screen said a draft had been refused by the specificity
statistic. §8.10 measured G3 and G4 *inverted*, which is why `gates.TELEMETRY`
exists and why §4 above describes fixing exactly this in S4; the queue was
missed. It is worse than the S4 version, because `g3_burstiness` and
`g4_specificity` always return `abstain`: no gate stack can ever produce that
row. The fixture was impossible data, and two gate rules certified the
picture it produced.

The fix is three things rather than one, because any one of them alone leaves
the hole open. The fixture now names `G6`, which can reject. The vocabulary
moved to `src/lib/api/gates.ts`, read from `contract.json` so S4 and the queue
cannot disagree about it again. And two tests now assert it:
`tests/contract.test.ts` that no fixture names a telemetry gate as a refusal,
and `api/tests/test_m7_contract.py` that the contract's two lists are
`gates.GATE_ORDER` and `gates.TELEMETRY` exactly. Key presence could never
have caught this — `failed_gate` was present and was a string.

**The tolerance was wrong by two orders of magnitude.** `maxDiffPixelRatio:
0.002` reads like a tight number and is 2,592 pixels on a 1440x900 frame. The
`G4` → `G6` correction moved 17 and 22 pixels; the old tolerance passed it
without a word. It is now `maxDiffPixels: 4` — above the one-pixel
antialiasing difference win32 actually produced, far below the smallest real
change actually measured. Three consecutive runs pass on win32 and three in
the container.
