/**
 * S4's review loop, and §6.5's accessibility obligations as assertions.
 *
 * Each `it` here corresponds to a sentence in the blueprint rather than to a
 * function in the component: the thing worth defending is that moving the
 * line moves what a screen reader announces, not that `setAt` increments.
 *
 * Every action is a visible button in the letter's toolbar. The arrow keys
 * still move the line, quietly, because a listbox that ignored them would be
 * the surprise; nothing else needs a key to be found.
 */

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { api } from '../src/lib/api/client';
import { stillCited } from '../src/screens/s4-review/SentenceEditor';
import { DRAFT, EDITED } from '../src/stories/fixtures';
import { Story } from '../src/stories/harness';

const PATH = `/draft/${DRAFT.draft_id}`;

function key(k: string, init: Partial<KeyboardEventInit> = {}): void {
  fireEvent.keyDown(window, { key: k, ...init });
}

function tool(name: string | RegExp): HTMLElement {
  const bar = screen.getByRole('toolbar', { name: 'Letter tools' });
  return within(bar).getByRole('button', { name });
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

  it('follows the arrow keys on aria-activedescendant, so a screen reader follows too', async () => {
    const letter = await openReview();
    expect(letter).toHaveAttribute('aria-activedescendant', 'line-0');
    key('ArrowDown');
    await waitFor(() => expect(letter).toHaveAttribute('aria-activedescendant', 'line-1'));
    key('ArrowDown');
    key('ArrowUp');
    await waitFor(() => expect(letter).toHaveAttribute('aria-activedescendant', 'line-1'));
    // And it stops at the top rather than wrapping: a wrap at line one moves
    // the selection somewhere the user was not looking.
    key('ArrowUp');
    key('ArrowUp');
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

  it('selects a line on click, and the toolbar acts on the line it names', async () => {
    const letter = await openReview();
    const lines = within(letter).getAllByRole('option');
    fireEvent.click(lines[1]!);
    await waitFor(() => expect(letter).toHaveAttribute('aria-activedescendant', 'line-1'));
    expect(screen.getByRole('toolbar', { name: 'Letter tools' })).toHaveTextContent('Line 2');
    fireEvent.click(tool('Edit line'));
    expect(await screen.findByLabelText('Line 2, as you want it')).toHaveValue(
      DRAFT.sentences[1]?.text,
    );
  });
});

describe('editing a line', () => {
  const FIELD = 'Line 1, as you want it';

  it('previews which citations survive, saves through the API, and says what happened', async () => {
    const saved = 'Hi Aditi — congrats on the launch.';
    const spy = vi.spyOn(api, 'editSentence').mockResolvedValue({
      ...EDITED,
      edit: { ordinal: 0, changed: true, kept: [], dropped: ['f-1'], passed: true, failed_gate: null },
    });
    try {
      await openReview();
      fireEvent.click(tool('Edit line'));
      const field = await screen.findByLabelText(FIELD);
      expect(field).toHaveValue(DRAFT.sentences[0]?.text);
      expect(screen.getByText(/Keeps the citation for/)).toBeInTheDocument();

      fireEvent.change(field, { target: { value: saved } });
      expect(screen.getByText(/Drops the citation for/)).toBeInTheDocument();

      fireEvent.click(screen.getByRole('button', { name: 'Save line' }));
      await waitFor(() => expect(spy).toHaveBeenCalledWith(DRAFT.draft_id, 0, saved));
      expect(
        await screen.findByText(/One citation dropped, because their words are gone/),
      ).toBeInTheDocument();
      await waitFor(() => expect(screen.queryByLabelText(FIELD)).toBeNull());
    } finally {
      spy.mockRestore();
    }
  });

  it('closes on Cancel or Escape and sends nothing', async () => {
    const spy = vi.spyOn(api, 'editSentence');
    try {
      await openReview();
      fireEvent.click(tool('Edit line'));
      await screen.findByLabelText(FIELD);
      fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
      await waitFor(() => expect(screen.queryByLabelText(FIELD)).toBeNull());

      fireEvent.click(tool('Edit line'));
      await screen.findByLabelText(FIELD);
      key('Escape');
      await waitFor(() => expect(screen.queryByLabelText(FIELD)).toBeNull());
      expect(spy).not.toHaveBeenCalled();
    } finally {
      spy.mockRestore();
    }
  });

  it('marks a line its author rewrote, citing nothing, as their own words', async () => {
    const letter = await openReview();
    const lines = within(letter).getAllByRole('option');
    const ask = lines[4];
    expect(ask).toHaveTextContent('your words');
    expect(ask?.querySelectorAll('.unbound')).toHaveLength(0);
    // And a model-written line that cites nothing still carries the hairline.
    expect(lines[2]?.querySelectorAll('.unbound').length).toBeGreaterThan(0);
  });

  it('reads the server re-anchoring rule the same way the server does', () => {
    expect(stillCited('We moved BILLING to Razorpay', 'billing')).toBe(true);
    expect(stillCited('We moved billing', 'Razorpay')).toBe(false);
    expect(stillCited('anything', '')).toBe(false);
    // "İ" lowers to two code units, so only an exact match counts past it.
    expect(stillCited('İstanbul office opened', 'OFFICE opened')).toBe(false);
    expect(stillCited('İstanbul office opened', 'office opened')).toBe(true);
  });
});

describe('the redaction test', () => {
  it('announces its result in the words §6.5 specifies', async () => {
    await openReview();
    const toggle = tool('Hide the facts');
    fireEvent.click(toggle);
    // "Redaction on. 12 of 61 words survive." — the numbers are this draft's.
    const said = await screen.findByText(/^Redaction on\. \d+ of \d+ words survive\.$/);
    expect(said).toBeInTheDocument();
    expect(toggle).toHaveAttribute('aria-pressed', 'true');
    expect(document.querySelectorAll('.redacted').length).toBeGreaterThan(0);
    fireEvent.click(tool('Show the facts'));
    await waitFor(() => expect(document.querySelectorAll('.redacted')).toHaveLength(0));
  });

  it('blacks out exactly the bound spans, which is what the swap test means', async () => {
    const letter = await openReview();
    fireEvent.click(tool('Hide the facts'));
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
    const toggle = await screen.findByRole('button', { name: /1 more considered, not used/ });
    fireEvent.click(toggle);
    expect(
      await screen.findByText('Left out: another fact of the same kind was used'),
    ).toBeInTheDocument();
  });

  it('reports the telemetry pair as measured, because §8.10 measured them inverted', async () => {
    await openReview();
    await screen.findByText('Rhythm');
    // Neither is drawn as a pass or a fail, whatever the outcome column says.
    for (const label of ['Rhythm', 'Specificity']) {
      const row = screen.getByText(label).closest('.check');
      expect(row?.className).toBe('check');
      expect(row?.textContent).toContain('Measured');
    }
  });

  it('reports a failing gate as a verdict, not a warning', async () => {
    await openReview();
    expect(await screen.findByText('1 failed')).toBeInTheDocument();
    const nli = screen.getByText('Entailment').closest('.check');
    expect(nli?.className).toContain('check--bad');
    expect(nli?.textContent).toContain('Failed');
  });

  it('shows the retracted citation rather than hiding the sentence', async () => {
    await openReview();
    const retracted = (
      await screen.findByText('Facts withdrawn since it was checked')
    ).closest('.check');
    expect(retracted?.textContent).toContain('1');
  });
});

describe('the toolbar', () => {
  it('puts every action on the screen, so none is secret (§6.3)', async () => {
    await openReview();
    for (const name of ['Edit line', 'Rewrite line', 'Rewrite letter', 'Hide the facts', 'Copy']) {
      expect(tool(name)).toBeInTheDocument();
    }
    expect(screen.getByRole('button', { name: /Approve & send/ })).toBeInTheDocument();
    // And no key cap anywhere: an action that needs one to be found is hidden.
    expect(document.querySelector('kbd')).toBeNull();
  });
});
