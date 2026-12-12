// Rule 1 of the CI design-system gate — §6.6, Appendix E.
//
//   Rule 1 is the one that matters. It makes the ban list mechanical, so the
//   failure mode in Part I §1.3 — fresh decisions under time pressure —
//   cannot recur.
//
// Appendix E states the configuration; this is that configuration, with the
// three corrections implementing it surfaced.
//
// 1. `declaration-property-value-disallowed-list` matches *values*, so the
//    regex `/^(?!var\(--r)/` Appendix E gives for `border-radius` matches
//    every value including `var(--r)` itself — a negative lookahead anchored
//    at the start still matches `var(--r-sm)` at offset 0 only if the
//    lookahead fails, and stylelint tests the regex anywhere in the value
//    unless anchored both ends. It is written here as an allowed-list instead,
//    which cannot be read two ways.
// 2. Appendix E's `font-size` rule uses `declaration-property-unit-allowed-list`
//    with an empty list, which bans units and permits unitless numbers — it
//    would allow `font-size: 13`. Paired here with a value allowed-list so
//    only `var(--text-*)` and `inherit` pass.
// 3. The space scale has to permit `0`, `1px`, `100%` and `auto` (§6.6 names
//    the first three), and percentages and `ch`/`fr` for layout. Without that
//    the rule bans `width: 100%` and nobody keeps it on for a week.
//
// `tokens.css` is the single exempted file. That exemption is the whole design.

const path = require('node:path');

/** The repository root, so `ignoreFiles` does not depend on the cwd. */
const REPO = path.resolve(__dirname, '..').split(path.sep).join('/');

/** Globs are always POSIX-separated, even on Windows. */
const posix = (...parts) => parts.join('/');

const COLOUR_LITERAL = [/#[0-9a-fA-F]{3,8}/, /\brgba?\(/, /\bhsla?\(/, /\boklch\(/, /\bcolor-mix\(/];

// A px length anywhere in a spacing or radius value, other than the three §6.6
// permits (`0`, `1px`, `100%`), is off-scale.
//
// This is a disallowed *regex* and not an allowed-list of values, because
// stylelint matches an allowed-list against the whole declaration value: a list
// of the twelve space tokens rejects `padding: 0 var(--s-5)` and
// `margin: 0 calc(var(--s-4) * -1)`, which are both perfectly on-scale. The
// first version of this file did exactly that, and the only way to keep a rule
// like that on is to turn it off.
//
// The lookbehind stops `--s-10px`-style false matches inside identifiers; the
// lookahead permits the hairline and zero.
const OFF_SCALE_PX = /(?<![\w.-])(?!0px)(?!1px)\d*\.?\d+px/;
const OFF_SCALE_RADIUS_PX = /(?<![\w.-])(?!0px)\d*\.?\d+px/;

const SPACING_PROPERTIES =
  '/^(margin|padding|gap|row-gap|column-gap|top|right|bottom|left|inset|translate)/';

const TEXT_TOKEN_RE = /^var\(--(text-(xs|sm|base|md|lg|xl|2xl)|prose)\)$/;

module.exports = {
  rules: {
    // ── colour literals: tokens only ────────────────────────────────────
    'declaration-property-value-disallowed-list': {
      '/^(color|background|background-color|background-image|border|border-color|border-top-color|border-right-color|border-bottom-color|border-left-color|outline-color|fill|stroke|box-shadow|text-shadow|caret-color|accent-color|text-decoration-color)$/':
        COLOUR_LITERAL,
      // §3.8's ban list, mechanically.
      'text-transform': ['uppercase'],
      // Positive tracking is decoration; §3.2 allows optical tightening only.
      'letter-spacing': [/^[0-9.]+(px|em|rem)$/],
      'font-weight': ['700', '800', '900', 'bold', 'bolder'],
      // No gradients on surfaces (§3.3). The one gradient in the product is
      // the ground, `--sky`, and it is declared in tokens.css — the file this
      // config exempts — and used as `var(--sky)`. That is the whole of the
      // exception: written once, named, and documented in §3.3, rather than a
      // second gradient that slipped past this rule by living in a token.
      '/^(background|background-image)$/': [/gradient\(/],
      // The space and radius scales (§3.4, §3.5).
      [SPACING_PROPERTIES]: [OFF_SCALE_PX],
      '/^border(-[a-z]+)?-radius$/': [OFF_SCALE_RADIUS_PX],
    },

    // ── the scales: nothing off-scale ───────────────────────────────────
    'declaration-property-value-allowed-list': {
      // Single-valued properties, where a whole-value allowed-list is exactly
      // the right shape.
      'font-size': [TEXT_TOKEN_RE, 'inherit'],
      'font-family': [/^var\(--font-/, 'inherit'],
      'transition-duration': [/^var\(--t-/, '0s'],
      'transition-timing-function': [/^var\(--ease/, 'linear'],
      'animation-timing-function': [/^var\(--ease/, 'linear'],
    },

    'declaration-property-unit-allowed-list': {
      '/^(font-size|letter-spacing)$/': [],
    },

    // ── hygiene that keeps the gate meaningful ──────────────────────────
    'color-named': 'never',
    'color-no-invalid-hex': true,
    'declaration-block-no-duplicate-properties': [true, { ignore: ['consecutive-duplicates'] }],
    'no-duplicate-selectors': true,
    'shorthand-property-no-redundant-values': true,
    'length-zero-no-unit': true,
  },

  // The prototype keeps its CSS inside a <style> element; postcss-html lets the
  // gate see it. A gate that only lints .css files would have missed every rule
  // in prototype/draft-review.html, which is where the prototype actually is.
  overrides: [
    {
      files: ['**/*.html'],
      customSyntax: 'postcss-html',
    },
  ],

  // Absolute, resolved from this file. stylelint resolves `ignoreFiles` globs
  // against the config's own directory, so a bare `**/tokens.css` here means
  // `web/**/tokens.css` and silently fails to exempt `prototype/tokens.css` —
  // which is the one file the whole gate depends on exempting.
  ignoreFiles: [
    posix(REPO, 'prototype/tokens.css'),
    posix(REPO, '**/tokens.css'),
    // Vendor CSS captured for Part II's reference study. It is evidence, not
    // our code, and linting someone else's tokens would say nothing.
    posix(REPO, 'reference/**'),
    // Superseded prototypes, kept for the WebGL notes (docs/20 is marked
    // superseded). Linting a design we have already rejected tells us nothing.
    posix(REPO, '**/archive/**'),
    posix(REPO, '**/node_modules/**'),
    // Build output. The gate's glob is `web/**/*.css`, which picks up
    // `web/dist` the moment rule 4 has built it — and minified CSS fails
    // `length-zero-no-unit` on a value the source never wrote. Linting
    // generated bytes says nothing about the design system.
    posix(REPO, 'web/dist/**'),
    posix(REPO, '**/visual/.artefacts/**'),
  ],
};
