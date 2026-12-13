/**
 * Rule 2 of §6.6's gate: axe-core on every screen story, zero violations.
 *
 * **What runs here, and what cannot.** jsdom has no layout and no painted
 * pixels, so axe's `color-contrast` rule and every check that depends on an
 * element's computed geometry (`target-size`, visibility by occlusion) cannot
 * run — axe reports them `incomplete`, not `passed`. Those are not skipped
 * quietly:
 *
 * - colour contrast is rule 3, which measures every token pair from
 *   `tokens.css` arithmetically and is strictly stronger than axe sampling
 *   whatever pairs happen to be on screen;
 * - the geometric rules are rule 5's territory, where a real browser renders
 *   the same stories.
 *
 * Everything axe *can* decide without a layout engine — roles, names,
 * required children, required attributes, label associations, heading order,
 * duplicate ids, ARIA attribute validity, list and table structure — runs,
 * and a violation fails the gate. That is the large majority of its ruleset
 * and all of §6.5's checklist.
 *
 *   node_modules/vitest/vitest.mjs run tests/a11y.test.tsx
 */

import axe, { type Result } from 'axe-core';
import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { STORIES, Story, readyRole } from '../src/stories/harness';
import { withViewport } from './setup';

/** Rules that need a layout engine. Named, with where they are covered. */
const NEEDS_LAYOUT = new Set([
  'color-contrast',
  'color-contrast-enhanced',
  'target-size',
  'scrollable-region-focusable',
]);

function describeViolations(violations: Result[]): string {
  return violations
    .map(
      (violation) =>
        `${violation.id} (${violation.impact}): ${violation.help}\n` +
        violation.nodes
          .slice(0, 3)
          .map((node) => `    ${node.target.join(' ')}\n      ${node.failureSummary ?? ''}`)
          .join('\n'),
    )
    .join('\n');
}

describe('rule 2 — axe-core on every screen story', () => {
  for (const story of STORIES) {
    it(`${story.id}: zero violations`, async () => {
      const restore = withViewport(800);
      try {
        const { container } = render(
          <Story path={story.path} seed={{ signedOut: 'signedOut' in story }} />,
        );
        // Wait for the screen itself, not a timer: a story that axe traversed
        // while it still said "Opening" would pass by testing a spinner.
        const ready = readyRole(story);
        await screen.findByRole(ready.role, { name: ready.name });
        await new Promise((resolve) => setTimeout(resolve, 0));

        const results = await axe.run(container, {
          resultTypes: ['violations'],
          rules: Object.fromEntries([...NEEDS_LAYOUT].map((id) => [id, { enabled: false }])),
        });
        expect(describeViolations(results.violations)).toBe('');
      } finally {
        restore();
      }
    }, 30_000);
  }

  // Not a story of its own: a story is photographed by rule 5 on both
  // platforms, and this is one paragraph on `s0-signin` that only a refused
  // link produces. axe still has to pass it, because it is the first thing
  // that person reads.
  it('s0-signin after a refused link: zero violations', async () => {
    const restore = withViewport(800);
    try {
      const { container } = render(
        <Story path="/?link=invalid" seed={{ signedOut: true }} />,
      );
      await screen.findByRole('alert');
      const results = await axe.run(container, {
        resultTypes: ['violations'],
        rules: Object.fromEntries([...NEEDS_LAYOUT].map((id) => [id, { enabled: false }])),
      });
      expect(describeViolations(results.violations)).toBe('');
    } finally {
      restore();
    }
  }, 30_000);

  it('has a story for every screen the client ships', () => {
    expect(STORIES.map((story) => story.id)).toEqual([
      's2-list',
      's3-profile',
      's4-review',
      's4-queue',
      's5-outbox',
      's1-intake',
      's0-connect',
      's8-settings',
      's0-signin',
    ]);
  });
});
