/**
 * S2's empty list is a wait while scoring runs, and an answer once it is done.
 *
 * Scoring runs on the tick after a résumé is read, so the first `GET /list`
 * usually answers with nobody scored. The screen used to ask once and keep
 * saying "Still looking" until a reload, long after the people were there. And
 * when a sweep finished having found nobody (a résumé read before the
 * companies were), it said "Still looking" forever about work that was never
 * coming.
 */

import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, onTestFinished as onTeardown, vi } from 'vitest';
import { api } from '../src/lib/api/client';
import type { ListResponse } from '../src/lib/api/schema';
import { listWait, STILL_LOOKING_POLL_MS } from '../src/screens/s2-list/ListScreen';
import { Story } from '../src/stories/harness';
import { LIST } from '../src/stories/fixtures';

const EMPTY: ListResponse = {
  ...LIST,
  rows: [],
  tiers: { strong: 0, worth: 0, thin: 0 },
  total: 0,
  scored: 0,
};
const SCORING: ListResponse = { ...EMPTY, scoring: true };
const FOUND_NOBODY: ListResponse = { ...EMPTY, scoring: false };

describe('listWait', () => {
  it('waits while a sweep is running and nothing is filtered', () => {
    expect(listWait(SCORING, {})).toBe('scoring');
    expect(listWait(SCORING, { tier: undefined, q: '' })).toBe('scoring');
  });

  it('says a finished sweep found nobody, rather than waiting on it', () => {
    expect(listWait(FOUND_NOBODY, {})).toBe('found-nobody');
  });

  it('does not wait once anyone is scored', () => {
    expect(listWait({ ...LIST, scoring: true }, {})).toBeNull();
  });

  it('does not wait on a filter that matched nobody: that answer is final', () => {
    expect(listWait(SCORING, { q: 'nobody by this name' })).toBeNull();
  });

  it('does not wait before the first answer, which has its own screen', () => {
    expect(listWait(undefined, {})).toBeNull();
  });
});

describe('S2 while scoring is still running', () => {
  it(
    'shows the people as soon as they are scored, without a reload, then stops asking',
    async () => {
      const list = vi.spyOn(api, 'list').mockResolvedValue(LIST);
      onTeardown(() => list.mockRestore());

      render(<Story path="/" seed={{ list: SCORING }} />);
      expect(await screen.findByRole('heading', { name: 'Still looking' })).toBeInTheDocument();
      expect(screen.getByText(/updates on its own/).closest('[role="status"]')).not.toBeNull();

      // The next poll brings the scored list in.
      expect(
        await screen.findByRole('group', { name: /People/ }, { timeout: STILL_LOOKING_POLL_MS * 2 }),
      ).toBeInTheDocument();
      expect(screen.queryByRole('heading', { name: 'Still looking' })).toBeNull();

      // And with people on screen, the list leaves the API alone.
      const calls = list.mock.calls.length;
      await new Promise((resolve) => setTimeout(resolve, STILL_LOOKING_POLL_MS + 500));
      expect(list.mock.calls.length).toBe(calls);
    },
    STILL_LOOKING_POLL_MS * 4,
  );
});

describe('S2 when the last sweep found nobody', () => {
  it(
    'does not poll for work that is not coming',
    async () => {
      const list = vi.spyOn(api, 'list').mockResolvedValue(FOUND_NOBODY);
      onTeardown(() => list.mockRestore());

      render(<Story path="/" seed={{ list: FOUND_NOBODY }} />);
      expect(await screen.findByRole('heading', { name: 'Nobody yet' })).toBeInTheDocument();
      await new Promise((resolve) => setTimeout(resolve, STILL_LOOKING_POLL_MS + 500));
      expect(list).not.toHaveBeenCalled();
    },
    STILL_LOOKING_POLL_MS * 3,
  );

  it(
    'looks again on request, then waits for the new sweep and shows who it found',
    async () => {
      const rescore = vi.spyOn(api, 'rescore').mockResolvedValue({
        enqueued: true,
        version: 1,
        detail: 'queued',
        trace_id: 'trace-rescore',
      });
      // The refetch after the click sees the sweep queued; the poll after
      // that sees it done, with people.
      const list = vi
        .spyOn(api, 'list')
        .mockResolvedValueOnce(SCORING)
        .mockResolvedValue({ ...LIST, scoring: false });
      onTeardown(() => {
        rescore.mockRestore();
        list.mockRestore();
      });

      render(<Story path="/" seed={{ list: FOUND_NOBODY }} />);
      fireEvent.click(await screen.findByRole('button', { name: 'Look again' }));

      await waitFor(() => expect(rescore).toHaveBeenCalledTimes(1));
      expect(await screen.findByRole('heading', { name: 'Still looking' })).toBeInTheDocument();
      expect(
        await screen.findByRole('group', { name: /People/ }, { timeout: STILL_LOOKING_POLL_MS * 2 }),
      ).toBeInTheDocument();
    },
    STILL_LOOKING_POLL_MS * 4,
  );

  it('says so when looking again did not go through', async () => {
    const rescore = vi.spyOn(api, 'rescore').mockRejectedValue(new Error('offline'));
    onTeardown(() => rescore.mockRestore());

    render(<Story path="/" seed={{ list: FOUND_NOBODY }} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Look again' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('did not go through');
    expect(screen.getByRole('button', { name: 'Look again' })).toBeEnabled();
  });
});
