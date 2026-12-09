/**
 * Vite, with four decisions worth stating.
 *
 * 1. `server.fs.allow` reaches one directory above the root. The prototype
 *    still links `prototype/tokens.css`, which `@import`s the canonical file
 *    under `src/tokens/`; nothing in the app imports upward, but the dev
 *    server refuses to serve outside the root without this and a future
 *    `@import` that crossed the line would fail only in dev.
 * 2. `manualChunks` is not used. §6.4's budget is "JS transferred, initial
 *    route", and the way to keep it is to split by route — which the router
 *    does with `lazyRouteComponent`, one chunk per screen, measured by
 *    `scripts/budgets.mjs`. Hand-grouping vendors on top of that moves bytes
 *    between chunks without removing any.
 * 3. `target: 'es2022'` because the browser support line is §6.5's, not
 *    IE's, and down-levelling async iteration costs bytes the budget counts.
 * 4. `sourcemap: 'hidden'`. The budget is measured over what a browser
 *    downloads for the route; a `.map` nobody requests must not count, and a
 *    missing map makes a production stack trace unreadable.
 */

import { fileURLToPath } from 'node:url';
import react from '@vitejs/plugin-react';
// `vitest/config` rather than `vite`, so the one config file can carry the
// `test` block. Two files would mean two copies of `root` and the alias set.
import { defineConfig } from 'vitest/config';

const HERE = fileURLToPath(new URL('.', import.meta.url));

export default defineConfig({
  root: HERE,
  plugins: [react()],
  server: {
    fs: { allow: [fileURLToPath(new URL('..', import.meta.url))] },
    port: 5173,
    // Compose bind-mounts `web/` into a Linux container, and a Windows or
    // macOS host's edits raise no filesystem event inside it — so the dev
    // server went on serving the code it started with, and a person editing
    // a screen was looking at the old one. Polling is opt-in: it costs CPU
    // on a native checkout, where the events arrive by themselves.
    ...(process.env['VITE_POLL'] ? { watch: { usePolling: true, interval: 300 } } : {}),
  },
  preview: { port: 4173 },
  build: {
    target: 'es2022',
    // `scripts/budgets.mjs` reads this to find out which chunks the initial
    // route actually downloads. Guessing from filenames would count the lazy
    // screens, and §6.4's budget is for the initial route.
    manifest: true,
    rollupOptions: {
      // Two entries: the application, and the screen-story page rules 2 and
      // 5 drive. `scripts/budgets.mjs` measures `index.html`'s graph by name,
      // so the stories' bytes are never counted against §6.4.
      input: {
        main: fileURLToPath(new URL('./index.html', import.meta.url)),
        stories: fileURLToPath(new URL('./stories.html', import.meta.url)),
      },
    },
    sourcemap: 'hidden',
    reportCompressedSize: false,
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./tests/setup.ts'],
    include: ['tests/**/*.test.{ts,tsx}'],
    css: true,
  },
});
