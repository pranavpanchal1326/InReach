/**
 * Rule 5 of §6.6's gate — "Playwright screenshots per screen, light and
 * dark, diffed".
 *
 * Four decisions, each of which a screenshot suite fails without.
 *
 * **1. Baselines are per platform, and that is Playwright's default, kept.**
 * Text rasterises differently on Windows and Linux; a baseline recorded on
 * one and diffed on the other fails on every glyph edge. `snapshotPathTemplate`
 * keeps `{platform}` in the path, so a developer's `-win32` baselines and
 * CI's `-linux` ones live side by side and neither invalidates the other. The
 * alternative — one baseline, generated inside the pinned
 * `mcr.microsoft.com/playwright` image — is better and is a docker dependency
 * this repository does not otherwise have; it is recorded in
 * `docs/00-open-gaps.md` rather than half-done.
 *
 * **2. The clock is frozen.** The fixtures carry absolute dates and the
 * screens render them as "9mo ago", so an unfrozen suite would diff against
 * its own baseline a month later. `page.clock` sets a fixed time in the spec.
 *
 * **3. Fonts are waited for, not assumed.** The three families come from
 * `fonts.gstatic.com`; a screenshot taken before they arrive is a screenshot
 * of the fallback stack, which differs from the baseline on every line.
 * `document.fonts.ready` is awaited. (Self-hosting them would remove the
 * network from the gate entirely — the same open gap §6.4's budget names.)
 *
 * **4. It runs against `vite preview`, not `vite dev`.** The gate's subject
 * is what ships: minified CSS, the real cascade order, no HMR runtime.
 */

import { defineConfig, devices } from '@playwright/test';

const PORT = 4173;

export default defineConfig({
  testDir: './visual',
  outputDir: './visual/.artefacts',
  snapshotPathTemplate: '{testDir}/baselines/{projectName}/{arg}-{platform}{ext}',
  fullyParallel: true,
  // Two, which is what a four-core CI runner gets by default. Measured on a
  // sixteen-core workstation: at its default of eight workers the glass
  // panels' text rasterised a handful of pixels differently under load (11
  // pixels, five light-theme screens, one run in three); at two, four runs
  // in four were identical. The noise is the machine's, so the fix is to run
  // it the way CI does rather than to widen `maxDiffPixels` past it.
  workers: 2,
  forbidOnly: !!process.env['CI'],
  retries: 0,
  reporter: process.env['CI'] ? [['list']] : [['list']],
  expect: {
    toHaveScreenshot: {
      // Four pixels, and every part of that is measured rather than feared.
      //
      // This was `maxDiffPixelRatio: 0.002`, justified by antialiasing
      // "differing by a pixel or two between runs on the same machine". The
      // justification is sound and the number did not follow from it: 0.2%
      // of a 1440x900 frame is 2,592 pixels. Correcting the review queue's
      // `G4` pill to `G6` — the whole point of a visual diff — moved 17 and
      // 22 pixels, and the old tolerance passed it in silence.
      //
      // Zero is the other wrong answer. Most runs here and in the pinned
      // container are pixel-identical, but win32 produced a one-pixel
      // difference on one screen, once, and a gate that cries wolf is a gate
      // people re-record past without looking.
      //
      // So: four. Above the noise actually observed (1), well under the
      // smallest real change actually observed (17). Absolute and not a
      // ratio, because the noise does not scale with the frame.
      maxDiffPixels: 4,
      animations: 'disabled',
      scale: 'css',
    },
  },
  use: {
    baseURL: `http://localhost:${PORT}`,
    viewport: { width: 1440, height: 900 },
    deviceScaleFactor: 1,
  },
  projects: [
    {
      name: 'dark',
      // `viewport` after the spread: `devices['Desktop Chrome']` carries its
      // own 1280x720, which silently overrode the top-level `use` and made
      // the first baselines 1280 wide — narrow enough that the list's trailing
      // column clipped. §6.1's shell has a 1120px floor; 1440x900 is the
      // laptop the design was drawn for.
      use: { ...devices['Desktop Chrome'], colorScheme: 'dark', viewport: { width: 1440, height: 900 } },
    },
    {
      name: 'light',
      use: { ...devices['Desktop Chrome'], colorScheme: 'light', viewport: { width: 1440, height: 900 } },
    },
  ],
  webServer: {
    command: `node node_modules/vite/bin/vite.js preview --port ${PORT} --strictPort`,
    url: `http://localhost:${PORT}/stories.html`,
    reuseExistingServer: !process.env['CI'],
    timeout: 60_000,
  },
});
