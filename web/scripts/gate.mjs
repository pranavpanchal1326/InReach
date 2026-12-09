/**
 * The CI design-system gate — §6.6, all five rules.
 *
 *   1  stylelint  no colour literals outside tokens/tokens.css
 *                 no px values outside the space scale, except 0, 1px, 100%
 *                 no border-radius outside the five radius tokens
 *                 no text-transform: uppercase
 *                 no positive letter-spacing
 *   2  a11y       axe-core on every screen story, zero violations
 *   3  contrast   unit test asserting every text/surface token pair >= 4.5:1
 *                 and every border/surface pair >= 3:1
 *   4  budgets    size-limit on the route bundles; fails the build when exceeded
 *   5  visual     Playwright: screenshots per screen, light and dark, diffed,
 *                 and every screen reachable at 375px (responsive.spec.ts)
 *
 * **All five run as of M7.** Rules 1 and 3 ran from M0, because they need
 * only the token file. Rules 2, 4 and 5 were blocked on the application and
 * each carried a tripwire in this runner; M7 built the screens, the tripwires
 * fired, and the three rules were implemented rather than re-deferred. That
 * was the point of writing them here instead of in a backlog — a deferred CI
 * rule with no tripwire is a rule that never arrives, and §1.3's failure mode
 * is fresh decisions under time pressure.
 *
 * What each of the three actually runs, and its honest limit:
 *
 *   2  `tests/a11y.test.tsx` under vitest — axe-core over every entry in
 *      `src/stories/harness.ts`'s STORIES, in jsdom. jsdom has no layout, so
 *      axe's `color-contrast` and geometry rules cannot run there; rule 3
 *      measures contrast from the tokens arithmetically and rule 5 renders
 *      the same stories in a real browser. The test file names them.
 *   4  `scripts/budgets.mjs` — builds, reads Vite's manifest, gzips the
 *      initial route's chunks. Three of §6.4's eight rows; the five that need
 *      a throttled browser are printed as unmeasured, with reasons.
 *   5  `playwright test` — the same stories, light and dark, 1440x900,
 *      against committed per-platform baselines.
 *
 * One check beyond §6.6 runs here too, labelled `extra` rather than numbered:
 * Appendix A must list exactly the tokens tokens.css defines. It is in this
 * runner because it is the same kind of guard — a mechanical check on the
 * design system, in CI, with no human in the loop — and because a check that
 * lives in its own forgotten script is a check that stops running. It is kept
 * out of the five so that "2 of 5 enforced" keeps meaning what §6.6 says.
 *
 *   node web/scripts/gate.mjs            # human
 *   node web/scripts/gate.mjs --json     # CI artefact
 */

import { execFileSync } from 'node:child_process';
import { existsSync, readdirSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const WEB = resolve(HERE, '..');
const REPO = resolve(WEB, '..');

const JSON_MODE = process.argv.includes('--json');

/**
 * Every child is invoked as `node <script> ...` with `shell: false`.
 *
 * Going through `npx` with `shell: true` breaks on any path containing a
 * space — "D:\AI Cold mailing" splits at "D:\AI" — and the repository this
 * was written in has one. Resolving the tool's own entry point and handing it
 * to the current Node is both faster and immune to quoting.
 */
function run(cmd, args, cwd = REPO) {
  try {
    const stdout = execFileSync(cmd, args, {
      cwd,
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'pipe'],
      shell: false,
    });
    return { ok: true, output: stdout };
  } catch (err) {
    return {
      ok: false,
      output: `${err.stdout ?? ''}${err.stderr ?? ''}` || String(err.message),
    };
  }
}

/**
 * Does the application exist yet?
 *
 * Kept after M7 built it, because the three rules below report a different
 * failure when it is missing than when it is broken: "there is nothing to
 * check" and "the check failed" are not the same message, and a fresh
 * checkout with no `web/src` should say the first.
 */
function appExists() {
  const srcDir = resolve(WEB, 'src');
  if (!existsSync(srcDir)) return false;
  return readdirSync(srcDir).length > 0;
}

/** `node_modules/<pkg>/<entry>`, or null when it is not installed. */
function bin(relative) {
  const path = resolve(WEB, 'node_modules', relative);
  return existsSync(path) ? path : null;
}

const NOT_INSTALLED = 'Run: npm --prefix web ci';

const rules = [];

// ── 1 — stylelint ──────────────────────────────────────────────────────
{
  const stylelintBin = resolve(WEB, 'node_modules/stylelint/bin/stylelint.mjs');
  const r = existsSync(stylelintBin)
    ? run(process.execPath, [
        stylelintBin, '--no-color',
        '--config', resolve(WEB, '.stylelintrc.cjs'),
        'prototype/**/*.css', 'prototype/**/*.html', 'web/**/*.css',
      ])
    : { ok: false, output: 'stylelint is not installed. Run: npm --prefix web ci' };
  rules.push({
    rule: 1,
    name: 'stylelint — the ban list, mechanically',
    status: r.ok ? 'pass' : 'fail',
    detail: r.ok
      ? 'no colour literals, off-scale spacing, off-token radius, uppercase or positive tracking outside tokens.css'
      : r.output.trim(),
    scope_note:
      'Covers margin/padding/gap/inset and radius. Component dimensions ' +
      '(width/height) are deliberately out of scope: §3.4 scopes the 4px scale ' +
      'to space, and control sizing has its own tokens (--control-h). ' +
      'Widening it would require size tokens that Appendix A does not define.',
  });
}

// ── 2 — a11y ───────────────────────────────────────────────────────────
{
  const vitest = bin('vitest/vitest.mjs');
  const r = !appExists()
    ? { ok: false, output: 'No web/src: there is nothing for axe-core to traverse.' }
    : vitest === null
      ? { ok: false, output: `vitest is not installed. ${NOT_INSTALLED}` }
      : run(process.execPath, [vitest, 'run', 'tests/a11y.test.tsx', '--reporter=dot'], WEB);
  rules.push({
    rule: 2,
    name: 'a11y — axe-core on every screen story, zero violations',
    status: r.ok ? 'pass' : 'fail',
    detail: r.ok
      ? 'every screen story traversed by axe-core, zero violations'
      : r.output.trim(),
    scope_note:
      'jsdom has no layout, so colour-contrast and geometry rules report ' +
      '`incomplete` rather than `passed` and are disabled explicitly in ' +
      'tests/a11y.test.tsx. Contrast is rule 3, measured from the tokens; ' +
      'geometry is rule 5, rendered in a browser.',
  });
}

// ── 3 — contrast ───────────────────────────────────────────────────────
{
  const r = run(process.execPath, [resolve(HERE, 'contrast.mjs')]);
  const summary = r.output.trim().split('\n').filter(Boolean).pop() ?? '';
  rules.push({
    rule: 3,
    name: 'contrast — every token pair against §3.9’s floor',
    status: r.ok ? 'pass' : 'fail',
    detail: r.ok ? summary.trim() : r.output.trim(),
  });
}

// ── 4 — budgets ────────────────────────────────────────────────────────
// Runs before rule 5 on purpose: it builds, and rule 5's `vite preview`
// serves what it built.
{
  const r = !appExists()
    ? { ok: false, output: 'No web/src: there is no bundle, so a budget would measure nothing.' }
    : run(process.execPath, [resolve(HERE, 'budgets.mjs')], WEB);
  const summary = r.output.trim().split('\n').filter(Boolean).pop() ?? '';
  rules.push({
    rule: 4,
    name: 'budgets — §6.4 on the route bundles',
    status: r.ok ? 'pass' : 'fail',
    detail: r.ok ? summary.replace(/^PASS\s+/, '') : r.output.trim(),
    scope_note:
      'Transfer sizes only. LCP, INP, CLS, 60 fps at 220k rows and 16 ms ' +
      'line selection need a throttled browser; scripts/budgets.mjs prints ' +
      'each as unmeasured with the reason rather than dropping it.',
  });
}

// ── 5 — visual ─────────────────────────────────────────────────────────
/**
 * Does this platform have any baseline at all?
 *
 * `{platform}` is in `snapshotPathTemplate`, so the directory existing says
 * nothing: it is full of another platform's images. Playwright's response to
 * a missing baseline is to write the actual image and fail, which reads as a
 * diff failure and is not one. Saying so here is the difference between a
 * contributor re-recording the right set and re-recording all of them.
 */
function hasBaselinesForThisPlatform(dir) {
  const suffix = `-${process.platform}.png`;
  return readdirSync(dir, { withFileTypes: true })
    .filter((entry) => entry.isDirectory())
    .some((entry) =>
      readdirSync(resolve(dir, entry.name)).some((file) => file.endsWith(suffix)),
    );
}

{
  const playwright = bin('@playwright/test/cli.js');
  const built = existsSync(resolve(WEB, 'dist/stories.html'));
  const baselines = resolve(WEB, 'visual/baselines');
  const r = !appExists()
    ? { ok: false, output: 'No web/src: a screenshot diff would have no screens to defend.' }
    : playwright === null
      ? { ok: false, output: `@playwright/test is not installed. ${NOT_INSTALLED}` }
      : !built
        ? { ok: false, output: 'No dist/stories.html — rule 4 builds it, and it did not.' }
        : !existsSync(baselines)
          ? {
              ok: false,
              output:
                'No committed baselines in web/visual/baselines. Record them with ' +
                '`npx playwright test --update-snapshots` and read every image before ' +
                'committing: a baseline recorded without being looked at defends nothing.',
            }
          : !hasBaselinesForThisPlatform(baselines)
            ? {
                ok: false,
                output:
                  `There are committed baselines, but none for \`${process.platform}\`. ` +
                  'Playwright does not skip a missing baseline — it writes the actual ' +
                  'image and fails — so without this check the gate reports a diff ' +
                  'failure for a diff that never happened. That is how CI first went ' +
                  'red on this rule.\n' +
                  'Record the Linux set in the image CI runs in, not in your own Linux:\n' +
                  '  docker run --rm --ipc=host -v "$PWD:/work" -w /work \\\n' +
                  '    mcr.microsoft.com/playwright:v1.65.2-noble \\\n' +
                  "    bash -lc 'npm ci && npm run build && npx playwright test " +
                  "--update-snapshots'\n" +
                  'For any other platform, see docs/00-open-gaps.md G10 first: a third ' +
                  'set is a decision, not a chore.',
              }
            : run(process.execPath, [playwright, 'test', '--reporter=line'], WEB);
  rules.push({
    rule: 5,
    name: 'visual — screenshots per screen, light and dark, diffed; plus 375px reachability',
    status: r.ok ? 'pass' : 'fail',
    detail: r.ok ? r.output.trim().split('\n').filter(Boolean).pop() ?? 'diffed' : r.output.trim(),
    scope_note:
      'Baselines are per platform (`{platform}` in snapshotPathTemplate), so ' +
      'a developer on Windows and CI on Linux each defend their own and ' +
      'neither invalidates the other. The Linux set and the CI job share one ' +
      'pinned image, mcr.microsoft.com/playwright:v1.65.2-noble, so that half ' +
      'is reproducible; a third platform is not — see docs/00-open-gaps.md G10. ' +
      'This rule runs every spec in `web/visual/`, which since M11 is two ' +
      'kinds of check: the screenshot diffs at 1440x900, and ' +
      '`responsive.spec.ts`, which asserts at 375px that no screen scrolls ' +
      'horizontally, that the nav is inside the viewport and that its links ' +
      "meet WCAG 2.2 SC 2.5.8's 24px. The phone layer is checked mechanically " +
      'and deliberately has no baselines: a second viewport in two themes ' +
      'would double every re-record to defend kerning nobody is defending.',
  });
}

// ── extra — Appendix A ↔ tokens.css ───────────────────────────────────
// Not one of the five. §6.6 governs the code; this governs the document that
// restates it, which §11.13 treats as the same problem for Appendix B.
{
  const r = run(process.execPath, [resolve(HERE, 'tokens_doc.mjs')]);
  const summary = r.output.trim().split('\n').filter(Boolean).pop() ?? '';
  rules.push({
    rule: 'extra',
    name: 'tokens — Appendix A lists exactly what tokens.css defines',
    status: r.ok ? 'pass' : 'fail',
    detail: r.ok ? summary.replace(/^PASS\s+/, '') : r.output.trim(),
    scope_note:
      'Names only. Appendix A abbreviates values (`11` for `11px`), so a ' +
      'value check would have to re-implement the formatting — at which ' +
      'point the appendix should be generated, as Appendix B is (§11.13). ' +
      'The §3.3 ratios are checked by measurement in rule 3.',
  });
}

const failed = rules.filter((r) => r.status === 'fail');
const blocked = rules.filter((r) => r.status === 'blocked');
const passed = rules.filter((r) => r.status === 'pass');
const numbered = rules.filter((r) => typeof r.rule === 'number');
const extras = rules.filter((r) => typeof r.rule !== 'number');

if (JSON_MODE) {
  console.log(
    JSON.stringify(
      {
        gate: 'BLUEPRINT.md §6.6 — the CI design-system gate',
        verdict: failed.length === 0 ? 'PASS' : 'FAIL',
        milestone: 'M7',
        running: numbered.filter((r) => r.status === 'pass').length,
        of: numbered.length,
        blocked: blocked.length,
        extra_checks: extras.length,
        rules,
      },
      null,
      2,
    ),
  );
} else {
  console.log('\n  the CI design-system gate — §6.6\n');
  for (const r of rules) {
    const mark = { pass: 'PASS   ', fail: 'FAIL   ', blocked: 'blocked' }[r.status];
    const label = typeof r.rule === 'number' ? `${r.rule}` : '+';
    console.log(`  ${mark} ${label}  ${r.name}`);
    for (const line of (r.detail ?? '').split('\n')) {
      if (line.trim()) console.log(`             ${line.trim()}`);
    }
    if (r.status === 'blocked') console.log(`             until: ${r.blocked_on}`);
    console.log();
  }
  console.log(
    failed.length === 0
      ? `  PASS  ${numbered.filter((r) => r.status === 'pass').length} of 5 rules enforced` +
        (blocked.length > 0 ? `; ${blocked.length} blocked, each with a tripwire` : '') +
        `; ${extras.length} extra check beyond §6.6`
      : `  FAIL  ${failed.length} rule(s) failing`,
  );
}

process.exit(failed.length === 0 ? 0 : 1);
