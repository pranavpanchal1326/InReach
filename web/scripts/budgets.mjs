/**
 * Rule 4 of §6.6's gate — the performance budgets of §6.4, enforced.
 *
 * §6.6 names `size-limit` for this. This is not `size-limit`, and the reason
 * is worth stating: `size-limit`'s useful mode (`@size-limit/preset-app`)
 * pulls Puppeteer to measure "time to interactive" in a headless Chrome it
 * downloads, and its byte mode would need a second description of which
 * chunks the initial route loads — which Vite already wrote into
 * `dist/.vite/manifest.json`. So this script reads the manifest, walks the
 * entry chunk's **static** imports, and gzips what a browser would download.
 * The number is the number §6.4 asks for, with one fewer dependency and no
 * second source of truth about the route graph.
 *
 * **What this measures.** Three of §6.4's eight rows:
 *
 *   JS transferred, initial route   <= 180 kB gzip
 *   CSS transferred                 <=  24 kB gzip
 *   Fonts                           <= 110 kB, 3 families, woff2, swap
 *
 * The font row is measured as far as it can be from here: the *families* and
 * `display=swap` are checked in `index.html` and in the route that loads the
 * serif, because those are ours. The bytes are not: the files come from
 * `fonts.gstatic.com`, which serves a different subset per browser, so a byte
 * figure measured here would be the figure for whatever downloaded it in CI
 * and not for the user. Self-hosting the three families is what would make
 * that row measurable, and it is recorded in `docs/00-open-gaps.md`.
 *
 * **What this cannot measure, named rather than quietly dropped.** LCP, INP,
 * CLS, 60 fps at 220k rows, and 16 ms from keypress to paint are properties
 * of a running browser under a 4x CPU throttle. A bundler sees none of them.
 * They are printed as `unmeasured` with the reason, which is the same
 * convention `api/tools/m8.py` uses for the clauses its drill cannot reach.
 *
 *   node web/scripts/budgets.mjs            # human
 *   node web/scripts/budgets.mjs --json     # CI artefact
 */

import { execFileSync } from 'node:child_process';
import { existsSync, readFileSync, statSync } from 'node:fs';
import { gzipSync } from 'node:zlib';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const WEB = resolve(HERE, '..');
const DIST = resolve(WEB, 'dist');
const MANIFEST = resolve(DIST, '.vite/manifest.json');

const JSON_MODE = process.argv.includes('--json');
const NO_BUILD = process.argv.includes('--no-build');

const KB = 1024;
const BUDGET = {
  js: 180 * KB,
  css: 24 * KB,
  fonts: 110 * KB,
  families: 3,
};

/** §6.4's rows that need a browser. Printed, never silently omitted. */
const UNMEASURED = {
  largest_contentful_paint:
    'LCP <= 1.6 s on a 4x CPU throttle. Needs a running browser; rule 5 has one, ' +
    'but a screenshot run is not a throttled load measurement and reporting it as ' +
    'one would be worse than reporting nothing.',
  interaction_to_next_paint: 'INP <= 120 ms. Same reason.',
  cumulative_layout_shift: 'CLS <= 0.02. Same reason.',
  list_scroll:
    '60 fps at 220k rows. `tests/s2-virtual.test.tsx` asserts the property that ' +
    'makes it possible — the DOM holds tens of rows, not 220,347 — which is a ' +
    'different claim from a frame rate, and is the one a test can hold.',
  line_selection:
    '<= 16 ms from keypress to paint. Measurable only with a real compositor; ' +
    'the registry is a map lookup for exactly this reason (see registry.ts).',
};

function build() {
  const vite = resolve(WEB, 'node_modules/vite/bin/vite.js');
  if (!existsSync(vite)) {
    throw new Error('vite is not installed. Run: npm --prefix web ci');
  }
  execFileSync(process.execPath, [vite, 'build', '--logLevel', 'warn'], {
    cwd: WEB,
    stdio: ['ignore', 'pipe', 'pipe'],
    shell: false,
  });
}

/** gzip at the default level, which is what a server with gzip on serves. */
function transferred(relative) {
  const path = resolve(DIST, relative);
  const raw = readFileSync(path);
  return { raw: statSync(path).size, gzip: gzipSync(raw).length };
}

/**
 * The files the initial route downloads: the entry chunk plus everything it
 * imports statically, transitively. `dynamicImports` is deliberately not
 * followed — those are the lazy screens, and counting them would make the
 * budget fail for code the initial route never requests.
 */
function initialRoute(manifest) {
  // By name, not by `isEntry`: the build has two entries and only one of
  // them is the application §6.4 budgets.
  const entryKey = 'index.html';
  const entry = manifest[entryKey];
  if (!entry) throw new Error(`no ${entryKey} entry in the manifest`);
  const js = new Set();
  const css = new Set();
  const seen = new Set();
  const walk = (key) => {
    if (seen.has(key)) return;
    seen.add(key);
    const chunk = manifest[key];
    if (!chunk) return;
    js.add(chunk.file);
    for (const sheet of chunk.css ?? []) css.add(sheet);
    for (const next of chunk.imports ?? []) walk(next);
  };
  walk(entryKey);
  const lazy = Object.entries(manifest)
    .filter(([key, chunk]) => !js.has(chunk.file) && key !== 'stories.html')
    .map(([, chunk]) => chunk);
  return { js: [...js], css: [...css], lazy };
}

/** The font families this app asks for, and how. Ours to check; bytes are not. */
function fonts() {
  const html = readFileSync(resolve(WEB, 'index.html'), 'utf8');
  const route = readFileSync(resolve(WEB, 'src/lib/format/fonts.ts'), 'utf8');
  const urls = [...html.matchAll(/https:\/\/fonts\.googleapis\.com\/css2\?[^"']+/g)].map((m) => m[0]);
  const routeUrls = [...route.matchAll(/https:\/\/fonts\.googleapis\.com\/css2\?[^"'\s]+/g)].map(
    (m) => m[0],
  );
  const all = [...urls, ...routeUrls];
  const families = new Set();
  for (const url of all) {
    for (const match of url.matchAll(/family=([^&:]+)/g)) families.add(decodeURIComponent(match[1]).replace(/\+/g, ' '));
  }
  return {
    families: [...families],
    all_swap: all.every((url) => url.includes('display=swap')),
    initial_document_families: [...urls].length,
    /** §6.4: "the serif is loaded on the review route only". */
    serif_is_route_scoped:
      routeUrls.some((url) => url.includes('Source+Serif')) &&
      !urls.some((url) => url.includes('Source+Serif')),
  };
}

function main() {
  if (!NO_BUILD) build();
  if (!existsSync(MANIFEST)) {
    throw new Error(`no manifest at ${MANIFEST}. Did the build run with build.manifest = true?`);
  }
  const manifest = JSON.parse(readFileSync(MANIFEST, 'utf8'));
  const route = initialRoute(manifest);

  const js = route.js.map((file) => ({ file, ...transferred(file) }));
  const css = route.css.map((file) => ({ file, ...transferred(file) }));
  const jsTotal = js.reduce((sum, f) => sum + f.gzip, 0);
  const cssTotal = css.reduce((sum, f) => sum + f.gzip, 0);
  const font = fonts();

  const checks = [
    {
      metric: 'js_initial_route_gzip',
      budget: BUDGET.js,
      measured: jsTotal,
      ok: jsTotal <= BUDGET.js,
      detail: `${js.length} chunk(s): ${js.map((f) => f.file).join(', ')}`,
    },
    {
      metric: 'css_gzip',
      budget: BUDGET.css,
      measured: cssTotal,
      ok: cssTotal <= BUDGET.css,
      detail: css.map((f) => f.file).join(', ') || 'none',
    },
    {
      metric: 'font_families',
      budget: BUDGET.families,
      measured: font.families.length,
      ok: font.families.length <= BUDGET.families && font.all_swap && font.serif_is_route_scoped,
      detail:
        `${font.families.join(', ')}; display=swap on every request: ${font.all_swap}; ` +
        `serif requested by the review route only: ${font.serif_is_route_scoped}. ` +
        'Bytes are served by fonts.gstatic.com and are not measured here — see the header.',
    },
  ];

  const failed = checks.filter((check) => !check.ok);

  if (JSON_MODE) {
    console.log(
      JSON.stringify(
        {
          rule: 'BLUEPRINT.md §6.6 rule 4 — the §6.4 budgets',
          verdict: failed.length === 0 ? 'PASS' : 'FAIL',
          checks,
          lazy_chunks: route.lazy.map((chunk) => ({
            file: chunk.file,
            gzip: transferred(chunk.file).gzip,
          })),
          unmeasured: UNMEASURED,
        },
        null,
        2,
      ),
    );
  } else {
    for (const check of checks) {
      const kb = (n) => `${(n / KB).toFixed(1)} kB`;
      console.log(
        `  ${check.ok ? 'PASS' : 'FAIL'}  ${check.metric}: ` +
          `${check.metric === 'font_families' ? check.measured : kb(check.measured)} of ` +
          `${check.metric === 'font_families' ? check.budget : kb(check.budget)}`,
      );
      console.log(`        ${check.detail}`);
    }
    for (const [metric, why] of Object.entries(UNMEASURED)) {
      console.log(`  ----  ${metric}: not measured here. ${why}`);
    }
    console.log(
      failed.length === 0
        ? `PASS  3 of §6.4's 8 rows enforced; ${Object.keys(UNMEASURED).length} need a browser`
        : `FAIL  ${failed.map((f) => f.metric).join(', ')} over budget`,
    );
  }

  process.exit(failed.length === 0 ? 0 : 1);
}

main();
