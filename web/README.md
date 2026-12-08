# `web` — the interface, and the gate that keeps it honest

Implements **M7 Review interface** (BLUEPRINT.md §10.2) and all five rules of
**§6.6's CI design-system gate**.

| Piece | Where | Blueprint |
| --- | --- | --- |
| the token layer — the only file with literal values | `src/tokens/tokens.css` | §3, §6.2, Appendix A |
| the keymap registry — one listener, declared scopes | `src/lib/keyboard/` | §6.3, Appendix D |
| S2, the list: tiers not ranks, reason-first rows, virtualised | `src/screens/s2-list/` | §5.2, docs/16 |
| S4, draft review: bound spans, evidence, gates, the redaction test | `src/screens/s4-review/` | §5.4, docs/06 |
| S5, the outbox: and the `uncertain` rows only a person can resolve | `src/screens/s5-outbox/` | §7.10, §9.3 |
| the API client, hand-written types, and the contract they are checked against | `src/lib/api/` | §6.1, gap G8 |
| the screen stories both gates iterate | `src/stories/` | §6.6 rules 2 and 5 |
| the five rules | `scripts/gate.mjs` | §6.6 |

`prototype/draft-review.html` is the design record the visual diff defends.
`prototype/tokens.css` is an `@import` of the canonical file here — one token
layer, two readers, no copy.

## Running it

```bash
npm ci
npm run dev          # http://localhost:5173, against an api on :8000
npm run typecheck    # tsc, strict, noUncheckedIndexedAccess
npm test             # 58 tests
node scripts/gate.mjs
```

`src/lib/api/contract.json` names the top-level keys each screen reads, per
route, and three things read it: `client.ts` asserts them at runtime,
`tests/contract.test.ts` asserts the story fixtures carry them, and
`api/tests/test_m7_contract.py` drives those routes against the real
application and asserts the live responses do. That is what stands in for the
generated client §6.1 asks for; `docs/00-open-gaps.md` G8 says why there isn't
one and what would produce it.

`VITE_API_BASE` overrides the API origin; it defaults to
`http://localhost:8000`. Nothing here holds a token — §4.2's session is an
`HttpOnly` cookie and every request is `credentials: 'include'`.

## The gate

```
PASS  1  stylelint — the ban list, mechanically
PASS  2  a11y — axe-core on every screen story, zero violations
PASS  3  contrast — every token pair against §3.9's floor
PASS  4  budgets — §6.4 on the route bundles
PASS  5  visual — Playwright screenshots per screen, light and dark, diffed
PASS  +  tokens — Appendix A lists exactly what tokens.css defines
```

Rules 2, 4 and 5 were `blocked` from M0 until M7, each with a tripwire in
`gate.mjs` that fired the moment `web/src` existed. **Each is narrower than
its one-line description, and the thing that enforces it says so:**

- **rule 2** runs axe in jsdom, which has no layout, so `color-contrast` and
  the geometry rules are disabled by name — contrast is rule 3, geometry is
  rule 5;
- **rule 4** measures three of §6.4's eight rows and prints the other five as
  `unmeasured` with the reason each needs a throttled browser;
- **rule 5** diffs **per-platform** baselines, so `-win32` and `-linux` images
  coexist and neither defends the other. Both sets are committed; the Linux
  set was recorded inside `mcr.microsoft.com/playwright:v1.65.2-noble`, which
  is the image the CI job runs in, pinned to the version `package.json`
  depends on.

Rule 5 needs a browser:

```bash
npx playwright install chromium
npm run visual            # diff against the committed baselines
npm run visual:update     # re-record — then read every image before committing
```

To re-record the **Linux** set, use the image CI uses, not your own Linux:

```bash
docker run --rm --ipc=host -v "$PWD:/work" -w /work   mcr.microsoft.com/playwright:v1.65.2-noble   bash -lc 'npm ci && npm run build && npx playwright test --update-snapshots'
```

A baseline recorded without being looked at defends nothing. Both defects
rule 5 has caught were found by reading images, not by a later run going red:
the list row pushing its signal strip off the right edge, and the review
queue drawing `G4` — a telemetry statistic that can never refuse anything —
as the red reason a draft was refused.

## What is not here

S1, S3, S6, S7 and S8; editing a sentence in place; the dismissal training
label; a generated API client; self-hosted fonts. Each is in
`docs/00-open-gaps.md` with what would close it, and
`docs/milestones/m7-exit-report.md` §7 says why none of them is a stub.
