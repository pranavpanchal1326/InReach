/**
 * The frame every screen mounts inside: sidebar, topbar, outlet.
 *
 * **It is also the door.** `GET /me` decides what renders at all: signed
 * out, the sign-in page and nothing else; the API unreachable, a page that
 * says so with a way to try again; signed in, the workspace. The screens'
 * own queries only start once the account is known, so a visitor who is not
 * signed in does not fire four requests that can only answer 401.
 *
 * The counts in the sidebar and the activity in the topbar are read here,
 * once, rather than by each screen — they are the same numbers on every route
 * and three screens fetching them would be three requests and three ways to
 * disagree.
 */

import { useQuery } from '@tanstack/react-query';
import { Link, Outlet, useRouterState } from '@tanstack/react-router';
import { useEffect } from 'react';
import { Palette } from './components/Palette';
import { Sidebar, type Counts } from './components/Sidebar';
import { SignIn } from './components/SignIn';
import { ApiError, api } from './lib/api/client';
import { usePalette } from './lib/keyboard/useKeymap';

const TITLE: Record<string, string> = {
  '/': 'People',
  '/review': 'Review',
  '/outbox': 'Sent',
  '/intake': 'Résumé',
  '/connect': 'Mailbox',
  '/settings': 'Settings',
};

/** The topbar's name for a path. An address no route answers is "Not found",
 *  not the last case of a chain that happened to be "Draft". */
function title(path: string): string {
  if (TITLE[path]) return TITLE[path];
  if (path.startsWith('/person/')) return 'Founder';
  if (path.startsWith('/draft/')) return 'Draft';
  return 'Not found';
}

function SearchIcon(): React.ReactNode {
  return (
    <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
      <circle cx="7" cy="7" r="4.6" />
      <path d="m10.6 10.6 3.2 3.2" strokeLinecap="round" />
    </svg>
  );
}

export function Shell(): React.ReactNode {
  const me = useQuery({
    queryKey: ['me'],
    queryFn: () => api.me(),
    staleTime: 60_000,
    // A 401 is the answer, not a failure to retry: it is how the shell knows
    // to show the sign-in page, and three retries would only delay it.
    retry: false,
  });

  if (me.isPending) {
    return (
      <div className="boot" role="status" aria-live="polite">
        <span className="visually-hidden">Loading InReach</span>
      </div>
    );
  }

  if (me.error instanceof ApiError && me.error.status === 401) return <SignIn />;

  if (me.isError || !me.data) {
    return (
      <div className="auth">
        <main className="auth__main" id="main">
          <section className="auth__card glass" aria-labelledby="down-title">
            <h1 id="down-title">InReach can’t be reached</h1>
            <p className="auth__lede">
              The app could not talk to its server. Check your connection; if it keeps happening,
              the server may be restarting.
            </p>
            <button
              type="button"
              className="btn btn--primary btn--lg btn--block"
              onClick={() => void me.refetch()}
            >
              Try again
            </button>
          </section>
        </main>
      </div>
    );
  }

  return <Workspace />;
}

/** Drafts still being written or checked: neither is ready to read yet. */
function inFlight(counts: Record<string, number> | undefined): number {
  return (counts?.['generating'] ?? 0) + (counts?.['gating'] ?? 0);
}

function Workspace(): React.ReactNode {
  const { setOpen } = usePalette();
  const path = useRouterState({ select: (state) => state.location.pathname });

  const me = useQuery({ queryKey: ['me'], queryFn: () => api.me(), staleTime: 60_000, retry: false });
  const queue = useQuery({
    queryKey: ['queue', null],
    queryFn: () => api.queue(),
    staleTime: 15_000,
    // While a letter is being written, look again soon so it appears in
    // Review without a reload; otherwise leave the API alone.
    refetchInterval: (query) => (inFlight(query.state.data?.counts) > 0 ? 4_000 : false),
  });
  const outbox = useQuery({ queryKey: ['outbox', undefined], queryFn: () => api.outbox() });

  const connected = (me.data?.mailboxes ?? []).filter((box) => box.status === 'connected');
  const ceiling = Math.max(0, ...connected.map((box) => box.daily_cap));
  const remaining = me.data?.quota_remaining['smtp_sends'] ?? 0;

  const counts: Counts = {
    review: queue.data?.counts['review'] ?? null,
    sent: outbox.data?.counts['sent'] ?? null,
    // Connected ones, not every row: a revoked mailbox in the count would
    // read as "you have one" on the screen whose job is to say you do not.
    mailboxes: me.data ? connected.length : null,
    room: ceiling > 0 ? { used: Math.max(0, ceiling - remaining), ceiling } : null,
  };

  const writing = inFlight(queue.data?.counts);

  // The window says which screen this is (WCAG 2.4.2), from the same `title()`
  // as the topbar, so the tab, the history menu and the crumb cannot disagree.
  const heading = title(path);
  useEffect(() => {
    document.title = `${heading} · InReach`;
  }, [heading]);

  return (
    <div className="shell">
      <Sidebar counts={counts} email={me.data?.email ?? null} />
      <div className="main glass">
        <header className="topbar">
          <div className="crumb">
            <b>{title(path)}</b>
          </div>
          {writing > 0 ? (
            <span className="pill pill--quiet" role="status">
              <span className="spin" aria-hidden="true" />
              Writing {writing} draft{writing === 1 ? '' : 's'}
            </span>
          ) : null}
          <div className="right">
            {me.data && connected.length === 0 && path !== '/connect' ? (
              // §5.0: asked for at the moment it is needed, and until then
              // stated rather than hidden — nothing can be sent without one.
              <Link to="/connect" className="pill pill--warn pill--link">
                Connect a mailbox to send
              </Link>
            ) : null}
            <button type="button" className="btn btn--ghost" onClick={() => setOpen(true)}>
              <SearchIcon />
              Search
            </button>
          </div>
        </header>
        <Outlet />
      </div>
      <Palette />
    </div>
  );
}
