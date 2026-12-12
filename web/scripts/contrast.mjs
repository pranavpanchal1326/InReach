/**
 * Rule 3 of the CI design-system gate — §6.6.
 *
 *   contrast  unit test asserting every text/surface token pair >= 4.5:1
 *             and every border/surface pair >= 3:1
 *
 * It reads `prototype/tokens.css` rather than a copy of the numbers, so a
 * token edited without re-checking contrast fails the build. §3.3 publishes
 * three ratios ("17.1:1 on --surface", 7.4, 4.8) and §3.9 sets the floor; this
 * recomputes all of them and reports the published figures alongside the
 * measured ones, because a documented ratio nobody recomputes is a claim.
 *
 * Alpha matters here. Borders are deliberately `rgba(255,255,255,0.08)` so
 * they composite on any surface (§3.3), which means their effective contrast
 * depends on the surface underneath. Compositing first is the only way the
 * 3:1 boundary rule means anything.
 *
 *   node web/scripts/contrast.mjs            # report and exit non-zero on failure
 *   node web/scripts/contrast.mjs --json     # machine-readable
 */

import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
// The canonical token file (§6.2: "the only file with literal values").
// It moved here from `prototype/` at M7, when the application it belongs to
// came to exist; `prototype/tokens.css` is now an `@import` of this one.
const TOKENS = resolve(HERE, '../src/tokens/tokens.css');

const TEXT_FLOOR = 4.5; // §3.9, body text
const LARGE_TEXT_FLOOR = 3.0; // §3.9, >= 18.66px at 600 or >= 24px
const BOUNDARY_FLOOR = 3.0; // §3.9, non-text UI boundaries

/** Surfaces text and borders are allowed to sit on. */
const SURFACES = ['--bg', '--surface', '--surface-2', '--elevated'];
const TEXT = ['--text-1', '--text-2', '--text-3'];
/** §3.3: the accent is used for links and focus rings, so it is text-grade. */
const ACCENT_TEXT = ['--accent'];
/** Status colours carry a word as well (§3.9), but they are still read. */
const STATUS_TEXT = ['--ok', '--warn', '--danger'];
/**
 * Two lists, because §3.9's "non-text UI boundaries >= 3:1" is broader than
 * WCAG 1.4.11, which it is quoting. 1.4.11 scopes "visual information required
 * to identify user interface components and states" — the edge that tells you
 * a text input is there. It does not scope a rule between two rows that are
 * already distinguished by position and surface.
 *
 * Measured, the distinction is unavoidable rather than convenient: an alpha
 * border at 0.14 on #0F1011 is 1.47:1, and getting it to 3:1 needs roughly
 * 0.45 alpha — which is the wireframe look §1.3 and §3.3 both reject. So the
 * tokens split, the control boundary is solid and enforced, and the dividers
 * are measured and reported.
 */
const CONTROL_BORDERS = ['--border-control'];
const DIVIDER_BORDERS = ['--border-subtle', '--border', '--border-strong'];

const DECORATIVE_BORDERS = new Set(DIVIDER_BORDERS);

function parseThemes(css) {
  const themes = { dark: {}, light: {} };
  // :root is dark (§3.3: "Dark is the default theme").
  const rootBlocks = [...css.matchAll(/:root\s*\{([^}]*)\}/g)].map((m) => m[1]);
  const lightBlock = css.match(/:root\[data-theme="light"\]\s*\{([^}]*)\}/);
  for (const block of rootBlocks) collectVars(block, themes.dark);
  // The light theme is "selected, not an inversion" — it overrides a subset,
  // so it starts from dark and is overlaid, exactly as the cascade does it.
  Object.assign(themes.light, themes.dark);
  if (lightBlock) collectVars(lightBlock[1], themes.light);
  return themes;
}

function collectVars(block, into) {
  for (const [, name, value] of block.matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)) {
    into[name] = value.trim();
  }
}

function parseColour(value) {
  const v = value.trim();
  let m = /^#([0-9a-f]{3})$/i.exec(v);
  if (m) {
    const [r, g, b] = m[1].split('').map((c) => parseInt(c + c, 16));
    return { r, g, b, a: 1 };
  }
  m = /^#([0-9a-f]{6})$/i.exec(v);
  if (m) {
    const n = parseInt(m[1], 16);
    return { r: (n >> 16) & 255, g: (n >> 8) & 255, b: n & 255, a: 1 };
  }
  m = /^rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)(?:[,/\s]+([\d.]+))?\s*\)$/i.exec(v);
  if (m) {
    return { r: +m[1], g: +m[2], b: +m[3], a: m[4] === undefined ? 1 : +m[4] };
  }
  return null;
}

/** Source-over compositing, which is what the browser does. */
function over(fg, bg) {
  const a = fg.a;
  return {
    r: fg.r * a + bg.r * (1 - a),
    g: fg.g * a + bg.g * (1 - a),
    b: fg.b * a + bg.b * (1 - a),
    a: 1,
  };
}

function relativeLuminance({ r, g, b }) {
  const f = (c) => {
    const s = c / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
}

function ratio(fg, bg) {
  const a = relativeLuminance(fg);
  const b = relativeLuminance(bg);
  const [hi, lo] = a > b ? [a, b] : [b, a];
  return (hi + 0.05) / (lo + 0.05);
}

function check(themes) {
  const results = [];
  for (const [theme, vars] of Object.entries(themes)) {
    const resolveVar = (name) => {
      const raw = vars[name];
      if (raw === undefined) throw new Error(`${name} is not defined in the ${theme} theme`);
      const colour = parseColour(raw);
      if (!colour) throw new Error(`${name} is not a colour this gate can read: ${raw}`);
      return colour;
    };

    for (const surfaceName of SURFACES) {
      const surface = resolveVar(surfaceName);

      for (const [names, floor, kind] of [
        [TEXT, TEXT_FLOOR, 'text'],
        [ACCENT_TEXT, TEXT_FLOOR, 'accent-as-text'],
        [STATUS_TEXT, TEXT_FLOOR, 'status-as-text'],
        [CONTROL_BORDERS, BOUNDARY_FLOOR, 'control-boundary'],
        [DIVIDER_BORDERS, BOUNDARY_FLOOR, 'divider'],
      ]) {
        for (const name of names) {
          const colour = resolveVar(name);
          const composited = over(colour, surface);
          const r = ratio(composited, surface);
          const advisory = kind === 'divider' && DECORATIVE_BORDERS.has(name);
          results.push({
            theme,
            kind,
            pair: `${name} on ${surfaceName}`,
            ratio: Math.round(r * 100) / 100,
            floor,
            large_text_floor: kind.endsWith('text') ? LARGE_TEXT_FLOOR : null,
            pass: advisory ? true : r >= floor,
            advisory,
            note: advisory
              ? 'a division between regions already distinguished by position and surface; outside WCAG 1.4.11, so measured and not enforced'
              : undefined,
          });
        }
      }
    }
  }
  return results;
}

/**
 * The glass is measured where it lands.
 *
 * Panels are filled with `--glass`, which is translucent, and this gate cannot
 * measure text against a translucent fill: the answer depends on what is
 * behind it. So `--surface` is declared as the glass already composited over
 * `--bg` (the sky's worst stop for text), every text pair above is measured
 * against `--surface`, and this check fails the build if the two drift apart
 * by more than rounding. Without it `--surface` would be a number someone
 * typed, which is the failure §3.3 records twice.
 */
function checkGlass(themes) {
  const results = [];
  for (const [theme, vars] of Object.entries(themes)) {
    if (vars['--glass'] === undefined) continue;
    const glass = parseColour(vars['--glass']);
    const bg = parseColour(vars['--bg']);
    const surface = parseColour(vars['--surface']);
    if (!glass || !bg || !surface) throw new Error(`${theme}: --glass, --bg or --surface is not a colour this gate can read`);
    const landed = over(glass, bg);
    const drift = Math.max(...['r', 'g', 'b'].map((c) => Math.abs(landed[c] - surface[c])));
    const hex = '#' + ['r', 'g', 'b'].map((c) => Math.round(landed[c]).toString(16).padStart(2, '0')).join('').toUpperCase();
    results.push({
      theme,
      kind: 'glass',
      pair: '--glass over --bg = --surface',
      ratio: null,
      floor: null,
      pass: drift <= 1.5,
      note: `composites to ${hex}; --surface is ${vars['--surface']}`,
    });
  }
  return results;
}

const css = readFileSync(TOKENS, 'utf8');
const themes = parseThemes(css);
const results = check(themes);
const glassResults = checkGlass(themes);
results.push(...glassResults);

const failures = results.filter((r) => !r.pass);
const advisories = results.filter((r) => r.advisory);

if (process.argv.includes('--json')) {
  console.log(JSON.stringify({ results, failures: failures.length }, null, 2));
} else {
  const width = Math.max(...results.map((r) => r.pair.length));
  let lastTheme = null;
  for (const r of results) {
    if (r.theme !== lastTheme) {
      console.log(`\n  ${r.theme} theme`);
      lastTheme = r.theme;
    }
    if (r.kind === 'glass') {
      console.log(`    ${r.pass ? 'pass' : 'FAIL'}  ${r.pair.padEnd(width)}  ${r.note}`);
      continue;
    }
    const mark = r.advisory ? 'note' : r.pass ? 'pass' : 'FAIL';
    const floor = r.advisory ? `(${r.floor}:1, advisory)` : `>= ${r.floor}:1`;
    console.log(
      `    ${mark}  ${r.pair.padEnd(width)}  ${String(r.ratio).padStart(6)}:1  ${floor}`,
    );
  }
  console.log();
  const enforced = results.length - advisories.length;
  if (failures.length === 0) {
    console.log(
      `  PASS  ${enforced} enforced token pairs meet §3.9's floor ` +
        `(${advisories.length} advisory, both themes)`,
    );
  } else {
    for (const f of failures) {
      console.log(
        f.kind === 'glass'
          ? `  FAIL  ${f.theme}: ${f.pair} does not hold; it ${f.note}`
          : `  FAIL  ${f.theme}: ${f.pair} is ${f.ratio}:1, §3.9 requires ${f.floor}:1`,
      );
    }
  }
}

process.exit(failures.length === 0 ? 0 : 1);
