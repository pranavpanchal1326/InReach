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
 *   5  visual     Playwright screenshots per screen, light and dark, diffed
 *
 * Rules 1 and 3 run at M0, because they need only `prototype/tokens.css`.
 * Rules 2, 4 and 5 need the application, which lands at M6 — so each of them
 * is **blocked on a precondition this runner checks**. The moment the
 * application exists, the precondition stops holding and the gate goes red
 * demanding the rule be implemented.
 *
 * That is the whole point of listing them here rather than in a backlog. A
 * deferred CI rule with no tripwire is a rule that never arrives: §1.3's
 * failure mode is fresh decisions under time pressure, and "we will add the
 * visual diff later" is one of them.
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

/** Does the application exist yet? Rules 2, 4 and 5 all hinge on this. */
function appExists() {
  const srcDir = resolve(WEB, 'src');
  if (!existsSync(srcDir)) return false;
  return readdirSync(srcDir).length > 0;
}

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
  const storiesExist = existsSync(resolve(WEB, 'stories')) || appExists();
  rules.push({
    rule: 2,
    name: 'a11y — axe-core on every screen story, zero violations',
    status: storiesExist ? 'fail' : 'blocked',
    blocked_on: 'M6 — the application. There are no screen stories to run axe against.',
    detail: storiesExist
      ? 'The application now exists, so this rule is no longer blocked and must be implemented before the gate can pass.'
      : 'No web/src and no web/stories: there is nothing for axe-core to traverse.',
    tripwire: 'web/src or web/stories existing',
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
{
  const hasApp = appExists();
  rules.push({
    rule: 4,
    name: 'budgets — size-limit on the route bundles',
    status: hasApp ? 'fail' : 'blocked',
    blocked_on: 'M6 — the application. There are no route bundles to measure.',
    detail: hasApp
      ? 'web/src exists, so route bundles exist: wire size-limit against §6.4’s budgets.'
      : 'No web/src: there is no bundle, so a budget on it would measure nothing.',
    tripwire: 'web/src existing',
  });
}

// ── 5 — visual ─────────────────────────────────────────────────────────
{
  const hasApp = appExists();
  const hasPlaywright =
    existsSync(resolve(WEB, 'playwright.config.ts')) ||
    existsSync(resolve(WEB, 'playwright.config.js'));
  rules.push({
    rule: 5,
    name: 'visual — Playwright screenshots per screen, light and dark, diffed',
    status: hasApp || hasPlaywright ? 'fail' : 'blocked',
    blocked_on: 'M6 — the screens. There is nothing to screenshot but the prototype.',
    detail:
      hasApp || hasPlaywright
        ? 'The application or a Playwright config exists: wire the per-screen diff.'
        : 'No web/src and no playwright config: a screenshot diff would have no baseline to defend.',
    tripwire: 'web/src or web/playwright.config.{ts,js} existing',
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
        milestone: 'M0',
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
      ? `  PASS  ${numbered.filter((r) => r.status === 'pass').length} of 5 rules enforced; ` +
        `${blocked.length} blocked on M6, each with a tripwire; ` +
        `${extras.length} extra check beyond §6.6`
      : `  FAIL  ${failed.length} rule(s) failing`,
  );
}

process.exit(failed.length === 0 ? 0 : 1);
