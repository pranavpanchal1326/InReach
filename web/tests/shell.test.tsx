/** Search, its two reserved keys, and the interactions on S0, S4 and S5 that matter. */

import { createMemoryHistory } from '@tanstack/react-router';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, onTestFinished as onTeardown, vi } from 'vitest';
import { ApiError, api } from '../src/lib/api/client';
import { Story } from '../src/stories/harness';
import { DRAFT, LIST, MAGIC_LINK } from '../src/stories/fixtures';

function key(k: string, init: Partial<KeyboardEventInit> = {}): void {
  fireEvent.keyDown(window, { key: k, ...init });
}

describe('search', () => {
  it('opens from the button anyone can see, and closes with Escape', async () => {
    render(<Story path="/review" />);
    await screen.findByRole('navigation', { name: 'Screens' });

    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    const palette = await screen.findByRole('dialog', { name: 'Search' });
    key('Escape');
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Search' })).toBeNull());
    expect(palette).not.toBeInTheDocument();
  });

  it('opens with Mod+K from inside a text field, which is what "cannot be shadowed" means', async () => {
    render(<Story path="/" />);
    const filter = await screen.findByRole('searchbox', { name: 'Search people' });
    filter.focus();
    key('k', { metaKey: true });
    expect(await screen.findByRole('dialog', { name: 'Search' })).toBeInTheDocument();
  });

  it('searches people from any screen, landing on the list already filtered', async () => {
    // The harness seeds only the unfiltered list; the filtered one is fetched.
    const list = vi.spyOn(api, 'list').mockResolvedValue(LIST);
    onTeardown(() => list.mockRestore());
    render(<Story path={`/draft/${DRAFT.draft_id}`} />);
    await screen.findByRole('listbox', { name: /The letter/ });
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    const palette = await screen.findByRole('dialog', { name: 'Search' });
    fireEvent.change(within(palette).getByRole('combobox'), { target: { value: 'Aditi' } });
    fireEvent.click(await within(palette).findByRole('option', { name: /Search people for/ }));
    const box = await screen.findByRole('searchbox', { name: 'Search people' });
    expect(box).toHaveValue('Aditi');
    await waitFor(() => expect(list).toHaveBeenCalledWith(expect.objectContaining({ q: 'Aditi' })));
  });
});

describe('S5 — the outbox', () => {
  it('leads with the number that must be zero, not with a table cell', async () => {
    render(<Story path="/outbox" />);
    const banner = await screen.findByText(/could not tell whether one letter arrived/);
    expect(banner).toBeInTheDocument();
    expect(banner.textContent).toContain('never retried on their own');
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

  it('offers to take back only a queued letter, and says what happened', async () => {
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
      const buttons = await screen.findAllByRole('button', { name: 'Take back' });
      expect(buttons).toHaveLength(1);
      fireEvent.click(buttons[0] as HTMLElement);
      await waitFor(() => expect(spy).toHaveBeenCalledWith('o-4'));
      expect(
        await screen.findByText(/will not be sent, and its draft is back in Review/),
      ).toBeInTheDocument();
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

  it('says which timezone the browser is in, so a new account starts there', async () => {
    // Every account used to begin in UTC: the link never said otherwise, so a
    // send window of 9–18 meant 14:30–23:30 in Bengaluru until Settings.
    const zone = vi
      .spyOn(Intl.DateTimeFormat.prototype, 'resolvedOptions')
      .mockReturnValue({ timeZone: 'Asia/Kolkata' } as Intl.ResolvedDateTimeFormatOptions);
    let body: unknown;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init: RequestInit) => {
        body = JSON.parse(String(init.body));
        return { ok: true, status: 202, text: async () => JSON.stringify(MAGIC_LINK) } as Response;
      }),
    );
    try {
      await api.magicLink('aarti@example.invalid', 'link:aarti@example.invalid');
      expect(body).toEqual({ email: 'aarti@example.invalid', timezone: 'Asia/Kolkata' });
    } finally {
      zone.mockRestore();
      vi.unstubAllGlobals();
    }
  });

  it('says a refused link cannot be used, then takes the cue out of the address', async () => {
    // Where `GET /auth/callback` sends a browser whose link it refused. It
    // used to leave the person on the API's JSON with nothing to click.
    const me = vi
      .spyOn(api, 'me')
      .mockRejectedValue(new ApiError(401, { title: 'Not signed in' }));
    const link = vi.spyOn(api, 'magicLink').mockResolvedValue(MAGIC_LINK);
    const history = createMemoryHistory({ initialEntries: ['/?link=invalid'] });
    try {
      render(<Story path="/?link=invalid" seed={{ signedOut: true }} history={history} />);
      const notice = await screen.findByRole('alert');
      expect(notice).toHaveTextContent('That sign-in link cannot be used.');
      // Not *why*: expired, spent and never-issued arrive here alike.
      expect(notice).not.toHaveTextContent(/expired|already used|never/i);
      // Out of the address, so a reload or a bookmark does not say it again,
      // and still on screen for the person who has just arrived.
      await waitFor(() => expect(history.location.search).toBe(''));
      expect(screen.getByRole('alert')).toBe(notice);

      fireEvent.change(screen.getByLabelText('Your email address'), {
        target: { value: 'aarti@example.invalid' },
      });
      fireEvent.click(screen.getByRole('button', { name: 'Get a sign-in link' }));
      await screen.findByText('A sign-in link was issued for aarti@example.invalid.');
      // The new link answers it; going back to the form does not repeat it.
      fireEvent.click(screen.getByRole('button', { name: 'Use a different email' }));
      await screen.findByLabelText('Your email address');
      expect(screen.queryByRole('alert')).toBeNull();
    } finally {
      me.mockRestore();
      link.mockRestore();
    }
  });

  it('says nothing about a link when none was refused', async () => {
    const me = vi
      .spyOn(api, 'me')
      .mockRejectedValue(new ApiError(401, { title: 'Not signed in' }));
    try {
      render(<Story path="/" seed={{ signedOut: true }} />);
      await screen.findByLabelText('Your email address');
      expect(screen.queryByRole('alert')).toBeNull();
    } finally {
      me.mockRestore();
    }
  });
});

describe('S4 — approving', () => {
  it('offers Undo, and Undo takes the approval back through the server', async () => {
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
      // Enter on the letter approves nothing: sending is one visible button.
      key('Enter');
      expect(approve).not.toHaveBeenCalled();
      fireEvent.click(screen.getByRole('button', { name: 'Approve & send' }));
      expect(
        await screen.findByText(/Queued to send to aditi@paylark\.example/),
      ).toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
      await waitFor(() => expect(withdraw).toHaveBeenCalledWith('o-9'));
      expect(await screen.findByText(/Taken back\. Nothing will be sent/)).toBeInTheDocument();
    } finally {
      approve.mockRestore();
      withdraw.mockRestore();
    }
  });
});

describe('the window title', () => {
  // WCAG 2.4.2: each view is titled. It was "InReach" on every screen, so the
  // tab, the history menu and a screen reader's page announcement could not
  // tell People from a draft.
  it('names the screen, the same way the topbar does', async () => {
    render(<Story path={`/draft/${DRAFT.draft_id}`} />);
    await screen.findByRole('listbox', { name: /The letter to Aditi Rao/ });
    await waitFor(() => expect(document.title).toBe('Draft · InReach'));
  });

  it('says it is the sign-in page when nobody is signed in', async () => {
    const me = vi
      .spyOn(api, 'me')
      .mockRejectedValue(new ApiError(401, { title: 'Not signed in' }));
    try {
      render(<Story path="/review" seed={{ signedOut: true }} />);
      await screen.findByLabelText('Your email address');
      expect(document.title).toBe('Sign in · InReach');
    } finally {
      me.mockRestore();
    }
  });
});

describe('an address no route answers', () => {
  it('keeps the shell, says so plainly, and offers the way back', async () => {
    render(<Story path="/queue" />);

    expect(await screen.findByRole('heading', { name: 'This page does not exist' })).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Go to People' }).getAttribute('href')).toBe('/');
    // The sidebar is still there, and the topbar does not call it a draft.
    expect(screen.getByRole('navigation', { name: 'Screens' })).toBeTruthy();
    expect(screen.getByText('Not found', { selector: '.crumb b' })).toBeTruthy();
    expect(screen.queryByText('Not Found')).toBeNull();
  });
});
