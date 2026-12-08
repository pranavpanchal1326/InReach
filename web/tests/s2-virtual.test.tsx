/**
 * §5.2's claim, as the only thing a test can actually hold about it.
 *
 * "220,347 rows must scroll at 60 fps" is a frame rate, and jsdom has no
 * compositor. What makes that frame rate possible is that the DOM holds the
 * rows on screen and not the rows in the list — so that is what is asserted
 * here, with the real number from §1: a list of 220,347 candidates renders
 * tens of nodes. `scripts/budgets.mjs` prints the frame-rate row as
 * unmeasured and points here, rather than claiming this test is that one.
 */

import { render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { Story } from '../src/stories/harness';
import { manyRows } from '../src/stories/fixtures';
import { withViewport } from './setup';

const CORPUS = 220_347;

let restore = () => {};
beforeEach(() => {
  restore = withViewport(800);
});
afterEach(() => restore());

describe('S2 at corpus scale', () => {
  it(`renders ${CORPUS.toLocaleString('en-IN')} candidates as tens of DOM rows`, async () => {
    render(<Story path="/" seed={{ list: manyRows(CORPUS) }} />);
    await screen.findByRole('group', { name: /Candidates/ });

    // The virtualiser measures on its ResizeObserver callback, which the
    // setup fires asynchronously through `requestAnimationFrame`.
    await waitFor(() => expect(document.querySelectorAll('.row').length).toBeGreaterThan(0));

    const rendered = document.querySelectorAll('.row').length;
    // Enough to fill 800px of 56px rows, and nowhere near the corpus.
    expect(rendered).toBeGreaterThan(5);
    expect(rendered).toBeLessThan(80);
    expect(rendered).toBeLessThan(CORPUS / 1000);
  });

  it('still reports the true counts in the rail, not the rendered ones', async () => {
    render(<Story path="/" seed={{ list: manyRows(CORPUS) }} />);
    await screen.findByRole('group', { name: /Candidates/ });
    // The tier counts come from the response, so folding or virtualising
    // cannot change them. A screen whose counts tracked the viewport would be
    // the subtlest way to lie about how many candidates there are.
    const strong = await screen.findByRole('button', { name: /Strong match/ });
    expect(strong.textContent).toMatch(/24483/);
  });
});
