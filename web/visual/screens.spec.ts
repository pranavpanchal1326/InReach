/**
 * Every screen story, light and dark, diffed against a committed baseline.
 *
 * The suite is generated from `STORIES`, the same list rule 2 iterates, so a
 * screen cannot be added to one gate and forgotten by the other.
 *
 * It also asserts the one thing a screenshot cannot: that the page reported
 * no console errors while rendering. A story that threw and caught would
 * photograph identically to one that did not, until the day it did not.
 */

import { expect, test } from '@playwright/test';
import { STORIES, readyRole } from '../src/stories/stories';

/** Frozen so "9mo ago" does not drift out of the baseline. See the config. */
const WHEN = new Date('2026-03-10T12:00:00.000Z');

for (const story of STORIES) {
  test(story.name, async ({ page }, info) => {
    const problems: string[] = [];
    page.on('console', (message) => {
      if (message.type() === 'error') problems.push(message.text());
    });
    page.on('pageerror', (error) => problems.push(error.message));

    await page.clock.setFixedTime(WHEN);
    const theme = info.project.name;
    await page.goto(`/stories.html?story=${story.id}&theme=${theme}`);

    // The screen itself, not a timer.
    const ready = readyRole(story);
    await page.getByRole(ready.role, { name: ready.name }).waitFor();
    await page.evaluate(() => document.fonts.ready);

    await expect(page).toHaveScreenshot(`${story.id}.png`);
    expect(problems, `console errors while rendering ${story.id}`).toEqual([]);
  });
}
