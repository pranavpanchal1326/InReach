/** The two reserved keys, the palette, and S5's one interaction that matters. */

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ApiError, api } from '../src/lib/api/client';
import { Story } from '../src/stories/harness';
import { DRAFT, MAGIC_LINK } from '../src/stories/fixtures';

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
    // Four messages, one uncertain: exactly one pair of verdict buttons.
    expect(screen.getAllByRole('button', { name: 'It arrived' })).toHaveLength(1);
  });

  it('shows a bounce as its class and DSN status, which is what feeds §7.4', async () => {
    render(<Story path="/outbox" />);
    expect(await screen.findByText(/hard_user · 5\.1\.1/)).toBeInTheDocument();
  });

  it('offers to withdraw only a queued letter, and says what happened', async () => {
    const spy = vi.spyOn(api, 'withdraw').mockResolvedValue({
      outbox_id: 'o-4',
      draft_id: 'd-9',
      recipient: 'founder@m8drill04.invalid',
      state: 'withdrawn',
      draft_state: 'review',
      trace_id: 'trace-withdraw',
    });
    try {
      render(<Story path="/outbox" />);
      const buttons = await screen.findAllByRole('button', { name: 'Withdraw' });
      expect(buttons).toHaveLength(1);
      fireEvent.click(buttons[0] as HTMLElement);
      await waitFor(() => expect(spy).toHaveBeenCalledWith('o-4'));
      expect(await screen.findByText(/will not send; its draft is back in review/)).toBeInTheDocument();
    } finally {
      spy.mockRestore();
    }
  });

  it('puts the replies first, the unclear one on top, and the rate with its caveat', async () => {
    render(<Story path="/outbox" />);
    const replies = await screen.findByRole('region', { name: 'Replies' });
    const rows = within(replies).getAllByRole('listitem');
    expect(rows[0]).toHaveTextContent('Rohan Iyer');
    expect(rows[0]).toHaveTextContent('unclear — needs you');
    expect(rows[1]).toHaveTextContent('referred you on');
    expect(rows[2]).toHaveTextContent('no reply yet');
    expect(replies).toHaveTextContent('2 replies to 12 letters');
    expect(replies).toHaveTextContent('a ratio over so few is not');
    expect(replies).not.toHaveTextContent('%');
    expect(within(replies).getByRole('link', { name: 'Aditi Rao' })).toHaveAttribute(
      'href',
      '/person/p-1',
    );
  });
});

describe('S0 — signing in', () => {
  it('does not say a link was emailed when the deployment sends none', async () => {
    const me = vi
      .spyOn(api, 'me')
      .mockRejectedValue(new ApiError(401, { title: 'Not signed in' }));
    const link = vi.spyOn(api, 'magicLink').mockResolvedValue(MAGIC_LINK);
    try {
      render(<Story path="/connect" seed={{ signedOut: true }} />);
      fireEvent.change(await screen.findByLabelText('Your email address'), {
        target: { value: 'aarti@example.invalid' },
      });
      fireEvent.click(screen.getByRole('button', { name: 'Get a sign-in link' }));
      const said = await screen.findByText('A sign-in link was issued for aarti@example.invalid.');
      const status = said.closest('[role="status"]') as HTMLElement;
      expect(status).toHaveTextContent('does not email sign-in links yet');
      expect(status).not.toHaveTextContent(/check (your|aarti)/i);
      expect(link).toHaveBeenCalledWith('aarti@example.invalid', 'link:aarti@example.invalid');
    } finally {
      me.mockRestore();
      link.mockRestore();
    }
  });
});

describe('S4 — approving', () => {
  it('offers ⌘Z, and ⌘Z withdraws the approval through the server', async () => {
    const approve = vi.spyOn(api, 'approve').mockResolvedValue({
      draft_id: DRAFT.draft_id,
      state: 'approved',
      idempotency_key: 'approve-key',
      outbox: {
        outbox_id: 'o-9',
        idempotency_key: 'content-hash',
        recipient: 'aditi@paylark.example',
        mailbox_id: 'm-1',
        state: 'queued',
        created: true,
        work_id: 1,
      },
      detail: 'Approved and queued.',
      trace_id: 'trace-approve',
    });
    const withdraw = vi.spyOn(api, 'withdraw').mockResolvedValue({
      outbox_id: 'o-9',
      draft_id: DRAFT.draft_id,
      recipient: 'aditi@paylark.example',
      state: 'withdrawn',
      draft_state: 'review',
      trace_id: 'trace-withdraw',
    });
    try {
      render(<Story path={`/draft/${DRAFT.draft_id}`} />);
      await screen.findByRole('listbox', { name: /The letter to Aditi Rao/ });
      key('Enter');
      expect(await screen.findByText(/Queued for aditi@paylark\.example/)).toBeInTheDocument();
      key('z', { ctrlKey: true });
      await waitFor(() => expect(withdraw).toHaveBeenCalledWith('o-9'));
      expect(await screen.findByText(/Withdrawn\. Nothing will send/)).toBeInTheDocument();
    } finally {
      approve.mockRestore();
      withdraw.mockRestore();
    }
  });
});
