/**
 * Every screen, at a phone's width, reachable.
 *
 * **This is a gate about one bug, and it is the bug that was there.**
 * `.shell` carried `min-width: 1120px`. A `min-width` does not make a layout
 * work at that width — it makes the browser scroll horizontally below it. So
 * at 375px the interface was a 1120px canvas with most of itself off the
 * right-hand edge, and the part off the edge included the nav. A founder who
 * opened the sign-in link in their phone's mail client got that.
 *
 * It is deliberately **not** a screenshot gate. Baselines at a second
 * viewport would double the images every change has to regenerate, in two
 * themes, to assert something no screenshot asserts well: a phone layout is
 * not a brand surface and nobody is defending its kerning. What matters is
 * mechanical and worth failing a build over — content that cannot be reached,
 * and controls too small to hit — so those are what this measures.
 *
 * The three assertions, and why each is the one that would catch a
 * regression:
 *
 * 1. **No horizontal overflow.** The original defect, stated directly. A
 *    single `min-width`, a wide table, or a `grid-template-columns` that
 *    forgot a breakpoint all show up here.
 * 2. **The nav is on screen.** Overflow could be absent while the thing you
 *    navigate with sits outside the viewport anyway, which is the same
 *    failure with a tidier scrollbar.
 * 3. **Tap targets.** A nav that fits by shrinking to 18px of height fits
 *    and cannot be used. 24px is WCAG 2.2's 2.5.8 minimum, which this
 *    repository already holds itself to in `tests/a11y.test.tsx`.
 */

import { expect, test } from '@playwright/test';
import { STORIES, readyRole } from '../src/stories/stories';

/** iPhone SE and a small Android, which is the narrowest thing worth serving. */
const PHONE = { width: 375, height: 812 };

/** WCAG 2.2 SC 2.5.8, Target Size (Minimum). */
const MIN_TAP = 24;

const WHEN = new Date('2026-03-10T12:00:00.000Z');

for (const story of STORIES) {
  test(`${story.name} — at 375px`, async ({ page }) => {
    await page.setViewportSize(PHONE);
    await page.clock.setFixedTime(WHEN);
    await page.goto(`/stories.html?story=${story.id}&theme=dark`);

    // The shell's nav on every signed-in story; the form on the sign-in page,
    // which has no nav because it is the only thing a visitor can do.
    const ready = readyRole(story);
    const nav = page.getByRole(ready.role, { name: ready.name });
    await nav.waitFor();
    await page.evaluate(() => document.fonts.ready);

    // 1. Nothing is off the right-hand edge. One pixel of slack for the
    //    sub-pixel rounding a fractional layout can produce; two would start
    //    hiding a real sliver of content.
    const overflow = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
    }));
    expect(
      overflow.scrollWidth,
      `${story.id} scrolls horizontally at ${PHONE.width}px ` +
        `(${overflow.scrollWidth} > ${overflow.clientWidth}): something on it has a width ` +
        'the viewport cannot hold.',
    ).toBeLessThanOrEqual(overflow.clientWidth + 1);

    // 2. The nav is actually within the viewport, not merely non-overflowing.
    const box = await nav.boundingBox();
    expect(box, `${story.id}: the nav has no box`).not.toBeNull();
    expect(box!.x, `${story.id}: the nav starts off the left edge`).toBeGreaterThanOrEqual(-1);
    expect(
      box!.x + box!.width,
      `${story.id}: the nav extends past the right edge`,
    ).toBeLessThanOrEqual(PHONE.width + 1);

    // 3. Every nav link is big enough to hit. The nav rather than every
    //    control on the page, because the nav is what is reachable from each
    //    story and is the thing the phone layout reshapes.
    const links = await nav.getByRole(ready.role === 'form' ? 'button' : 'link').all();
    expect(links.length, `${story.id}: no nav links found`).toBeGreaterThan(0);
    for (const link of links) {
      const hit = await link.boundingBox();
      const label = (await link.textContent())?.trim() ?? '?';
      expect(hit, `${story.id}: "${label}" has no box`).not.toBeNull();
      expect(
        Math.min(hit!.width, hit!.height),
        `${story.id}: the nav link "${label}" is ${hit!.width}×${hit!.height}, ` +
          `below WCAG 2.2 SC 2.5.8's ${MIN_TAP}px`,
      ).toBeGreaterThanOrEqual(MIN_TAP);
    }
  });
}
