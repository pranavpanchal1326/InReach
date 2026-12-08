/** The two reserved keys, the palette, and S5's one interaction that matters. */

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { Story } from '../src/stories/harness';
import { DRAFT } from '../src/stories/fixtures';

function key(k: string, init: Partial<KeyboardEventInit> = {}): void {
  fireEvent.keyDown(window, { key: k, ...init });
}

describe('the reserved keys', () => {
  it('opens the palette with Mod+K and closes it with Escape', async () => {
    render(<Story path="/review" />);
    await screen.findByRole('navigation', { name: 'Screens' });

    key('k', { metaKey: true });
    const palette = await screen.findByRole('dialog', { name: 'Command palette' });
    key('Escape');
    await waitFor(() =>
      expect(screen.queryByRole('dialog', { name: 'Command palette' })).toBeNull(),
    );
    expect(palette).not.toBeInTheDocument();
  });

  it('opens it from inside a text field, which is what "cannot be shadowed" means', async () => {
    render(<Story path="/" />);
    const filter = await screen.findByRole('searchbox', { name: 'Filter candidates' });
    filter.focus();
    // A plain `j` here must not move the list; `⌘K` must still open.
    key('j');
    key('k', { metaKey: true });
    expect(await screen.findByRole('dialog', { name: 'Command palette' })).toBeInTheDocument();
  });

  it('lists the current screen\u2019s bindings, so a quiet one is still reachable', async () => {
    render(<Story path={`/draft/${DRAFT.draft_id}`} />);
    await screen.findByRole('listbox', { name: /The letter/ });
    key('k', { metaKey: true });
    const palette = await screen.findByRole('dialog', { name: 'Command palette' });
    // `ArrowDown` is registered `quiet`, so the status bar hides it — §6.3
    // allows that only because the palette does not.
    expect(within(palette).getByText('Redaction test')).toBeInTheDocument();
    expect(document.querySelector('.statusbar')?.textContent).not.toContain('↓');
  });
});

describe('S5 — the outbox', () => {
  it('leads with the number that must be zero, not with a table cell', async () => {
    render(<Story path="/outbox" />);
    const banner = await screen.findByText(/1 message with no determinable outcome/);
    expect(banner).toBeInTheDocument();
    expect(banner.textContent).toContain('Nothing retries them');
  });

  it('offers the two verdicts §7.10 asks a person for, and only on an uncertain row', async () => {
    render(<Story path="/outbox" />);
    expect(await screen.findByRole('button', { name: 'It arrived' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'It did not' })).toBeInTheDocument();
    // Three messages, one uncertain: exactly one pair of verdict buttons.
    expect(screen.getAllByRole('button', { name: 'It arrived' })).toHaveLength(1);
  });

  it('shows a bounce as its class and DSN status, which is what feeds §7.4', async () => {
    render(<Story path="/outbox" />);
    expect(await screen.findByText(/hard_user · 5\.1\.1/)).toBeInTheDocument();
  });
});
