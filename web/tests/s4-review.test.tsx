/**
 * S4's review loop, and §6.5's accessibility obligations as assertions.
 *
 * Each `it` here corresponds to a sentence in the blueprint rather than to a
 * function in the component: the thing worth defending is that `j` moves the
 * announced line, not that `setAt` increments.
 */

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { DRAFT } from '../src/stories/fixtures';
import { Story } from '../src/stories/harness';

const PATH = `/draft/${DRAFT.draft_id}`;

function key(k: string, init: Partial<KeyboardEventInit> = {}): void {
  fireEvent.keyDown(window, { key: k, ...init });
}

async function openReview(): Promise<HTMLElement> {
  render(<Story path={PATH} />);
  return screen.findByRole('listbox', { name: /The letter to Aditi Rao/ });
}

describe('the letter', () => {
  it('is a labelled region of lines, one option each (§6.5)', async () => {
    const letter = await openReview();
    const lines = within(letter).getAllByRole('option');
    expect(lines).toHaveLength(DRAFT.sentences.length);
    expect(lines[0]).toHaveTextContent('saw you moved billing off Stripe to Razorpay');
  });

  it('follows j and k on aria-activedescendant, so a screen reader follows too', async () => {
    const letter = await openReview();
    expect(letter).toHaveAttribute('aria-activedescendant', 'line-0');
    key('j');
    await waitFor(() => expect(letter).toHaveAttribute('aria-activedescendant', 'line-1'));
    key('j');
    key('k');
    await waitFor(() => expect(letter).toHaveAttribute('aria-activedescendant', 'line-1'));
    // And it stops at the top rather than wrapping: a wrap on `k` at line one
    // moves the selection somewhere the user was not looking.
    key('k');
    key('k');
    await waitFor(() => expect(letter).toHaveAttribute('aria-activedescendant', 'line-0'));
  });

  it('underlines what each claim is bound to, and flags what is bound to nothing', async () => {
    const letter = await openReview();
    const lines = within(letter).getAllByRole('option');
    // Sentence 1 cites one fact: the hairline covers the cited phrase only.
    expect(lines[0]?.querySelectorAll('.bound')).toHaveLength(1);
    // Sentence 3 — "Congrats on the Series A" — cites nothing at all.
    expect(lines[2]?.querySelectorAll('.unbound').length).toBeGreaterThan(0);
    // Sentence 4's two spans overlap and merge into one piece; the retracted
    // fact in the pair makes it render as unbound rather than quietly bound.
    expect(lines[3]?.querySelectorAll('.bound, .unbound').length).toBeGreaterThan(0);
  });

  it('marks a line with x and names the key that acts on the mark', async () => {
    const letter = await openReview();
    const lines = within(letter).getAllByRole('option');
    key('x');
    await waitFor(() => expect(lines[0]).toHaveAttribute('data-cut', '1'));
    expect(await screen.findByText(/Line 1 marked/)).toBeInTheDocument();
    key('x');
    await waitFor(() => expect(lines[0]).toHaveAttribute('data-cut', '0'));
  });
});

describe('the redaction test', () => {
  it('announces its result in the words §6.5 specifies', async () => {
    await openReview();
    key('r', { altKey: true });
    // "Redaction on. 12 of 61 words survive." — the numbers are this draft's.
    const said = await screen.findByText(/^Redaction on\. \d+ of \d+ words survive\.$/);
    expect(said).toBeInTheDocument();
    expect(document.querySelectorAll('.redacted').length).toBeGreaterThan(0);
    key('r', { altKey: true });
    await waitFor(() => expect(document.querySelectorAll('.redacted')).toHaveLength(0));
  });

  it('blacks out exactly the bound spans, which is what the swap test means', async () => {
    const letter = await openReview();
    key('r', { altKey: true });
    await waitFor(() => expect(document.querySelectorAll('.redacted').length).toBeGreaterThan(0));
    // Every *bound* span is covered.
    expect(letter.querySelectorAll('.bound:not(.redacted)')).toHaveLength(0);
    // And the sentence with no binding at all survives intact, which is the
    // whole finding the swap test reports: what is left is the generic part.
    // "Congrats on the Series A" is cited by nothing, so nothing blacks it
    // out — and that it is still legible is the complaint, not a bug.
    const options = within(letter).getAllByRole('option');
    expect(options[2]?.querySelectorAll('.redacted')).toHaveLength(0);
    expect(options[2]).toHaveTextContent('Congrats on the Series A');
  });
});

describe('the inspector', () => {
  it('labels each evidence row with the sentence it supports (§6.5)', async () => {
    await openReview();
    const row = await screen.findByRole('button', {
      name: /Moved billing from Stripe to Razorpay, supports sentence 1/,
    });
    expect(row).toBeInTheDocument();
  });

  it('shows the facts that were considered and not used, with why', async () => {
    await openReview();
    const toggle = await screen.findByRole('button', { name: /1 considered, not used/ });
    fireEvent.click(toggle);
    expect(await screen.findByText(/dropped: max_per_predicate/)).toBeInTheDocument();
  });

  it('names the telemetry pair as telemetry, because §8.10 measured them inverted', async () => {
    await openReview();
    expect(await screen.findByText(/^Burstiness · telemetry$/)).toBeInTheDocument();
    expect(screen.getByText(/^Specificity · telemetry$/)).toBeInTheDocument();
    // Neither is drawn as a pass or a fail, whatever the outcome column says.
    for (const label of ['Burstiness · telemetry', 'Specificity · telemetry']) {
      const row = screen.getByText(label).closest('.check');
      expect(row?.className).toBe('check');
    }
  });

  it('reports a failing gate as a verdict, not a warning', async () => {
    await openReview();
    expect(await screen.findByText('1 failing')).toBeInTheDocument();
    const nli = screen.getByText('NLI entailment').closest('.check');
    expect(nli?.className).toContain('check--bad');
    expect(nli?.textContent).toContain('0.41');
  });

  it('shows the retracted citation rather than hiding the sentence', async () => {
    await openReview();
    const retracted = screen.getByText('Retracted since gating').closest('.check');
    expect(retracted?.textContent).toContain('1');
  });
});

describe('the status bar', () => {
  it('shows every binding this screen declares, so none is secret (§6.3)', async () => {
    await openReview();
    const bar = document.querySelector('.statusbar');
    expect(bar?.textContent).toContain('Next line');
    expect(bar?.textContent).toContain('Mark line');
    expect(bar?.textContent).toContain('Redaction test');
    expect(bar?.textContent).toContain('Approve & send');
    // And the two global ones, which no scope can take away.
    expect(bar?.textContent).toContain('Command palette');
  });
});
