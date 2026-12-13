/**
 * The frame every screen mounts inside: sidebar, topbar, outlet, status bar.
 *
 * The counts in the sidebar and the pipeline state on the right of the status
 * bar are read here, once, rather than by each screen — they are the same
 * numbers on every route and three screens fetching them would be three
 * requests and three ways to disagree.
 */

import { useQuery } from '@tanstack/react-query';
import { Outlet, useRouterState } from '@tanstack/react-router';
import { Palette } from './components/Palette';
import { Sidebar, type Counts } from './components/Sidebar';
import { StatusBar } from './components/StatusBar';
import { api } from './lib/api/client';
import { usePalette } from './lib/keyboard/useKeymap';

const TITLE: Record<string, string> = {
  '/': 'People',
  '/review': 'Review',
  '/outbox': 'Sent',
  '/intake': 'Résumé',
  '/connect': 'Mailbox',
  '/settings': 'Settings',
};

export function Shell(): React.ReactNode {
  const { setOpen } = usePalette();
  const path = useRouterState({ select: (state) => state.location.pathname });

  const me = useQuery({ queryKey: ['me'], queryFn: () => api.me(), staleTime: 60_000 });
  const queue = useQuery({ queryKey: ['queue', null], queryFn: () => api.queue(), staleTime: 15_000 });
  const outbox = useQuery({ queryKey: ['outbox', undefined], queryFn: () => api.outbox() });

  const ceiling = Math.max(
    0,
    ...(me.data?.mailboxes ?? [])
      .filter((box) => box.status === 'connected')
      .map((box) => box.daily_cap),
  );
  const remaining = me.data?.quota_remaining['smtp_sends'] ?? 0;

  const counts: Counts = {
    people: null,
    review: queue.data?.counts['review'] ?? null,
    sent: outbox.data?.counts['sent'] ?? null,
    // Connected ones, not every row: a revoked mailbox in the count would
    // read as "you have one" on the screen whose job is to say you do not.
    mailboxes: me.data ? me.data.mailboxes.filter((box) => box.status === 'connected').length : null,
    room: ceiling > 0 ? { used: Math.max(0, ceiling - remaining), ceiling } : null,
  };

  // docs/16: "pipeline state on the right (`enriching 12 · generating 3 ·
  // queue 41`)". Only the two this account can actually see are shown — the
  // ingest counters are the operator's (§10), not this user's, and inventing
  // them here would be a number-shaped thing.
  const right = [
    `generating ${queue.data?.counts['generating'] ?? 0}`,
    `review ${queue.data?.counts['review'] ?? 0}`,
    `queued ${outbox.data?.counts['queued'] ?? 0}`,
  ].join(' · ');

  return (
    <div className="shell">
      <Sidebar counts={counts} />
      <div className="main glass">
        <header className="topbar">
          <div className="crumb">
            <b>{TITLE[path] ?? (path.startsWith('/person/') ? 'Founder' : 'Draft')}</b>
          </div>
          {me.data && me.data.mailboxes.every((box) => box.status !== 'connected') ? (
            // §5.0: asked for at the moment it is needed, and until then
            // stated rather than hidden — nothing can be sent without one.
            <span className="pill pill--warn" role="status">
              no mailbox connected
            </span>
          ) : null}
          <div className="right">
            <button type="button" className="btn btn--ghost" onClick={() => setOpen(true)}>
              Search
            </button>
          </div>
        </header>
        <Outlet />
      </div>
      <StatusBar right={right} />
      <Palette />
    </div>
  );
}
