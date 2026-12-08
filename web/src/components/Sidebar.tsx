/** The nav, the counts, and today's warmup room. Ported from the prototype. */

import { Link } from '@tanstack/react-router';

function PeopleIcon(): React.ReactNode {
  return (
    <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" aria-hidden="true">
      <circle cx="8" cy="5.5" r="2.6" />
      <path d="M2.6 13.4c0-2.6 2.4-4.2 5.4-4.2s5.4 1.6 5.4 4.2" />
    </svg>
  );
}

function ReviewIcon(): React.ReactNode {
  return (
    <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" aria-hidden="true">
      <rect x="2.4" y="2.6" width="11.2" height="10.8" rx="1.8" />
      <path d="M5.2 6.4h5.6M5.2 9.4h3.4" />
    </svg>
  );
}

function SentIcon(): React.ReactNode {
  return (
    <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" aria-hidden="true">
      <path d="M13.6 3.2 2.4 7.4l4.2 1.9 1.9 4.2 5.1-10.3Z" />
      <path d="M6.6 9.3 9.8 6" />
    </svg>
  );
}

export interface Counts {
  people: number | null;
  review: number | null;
  sent: number | null;
  /** §7.6's warmup ladder: today's ceiling and what is used of it. */
  room: { used: number; ceiling: number } | null;
}

export function Sidebar({ counts }: { counts: Counts }): React.ReactNode {
  const room = counts.room;
  const fill = room && room.ceiling > 0 ? Math.min(1, room.used / room.ceiling) : 0;

  // `aria-label` because the screens have an `<aside>` of their own, and two
  // unlabelled complementary landmarks are indistinguishable to a screen
  // reader navigating by landmark — axe's `landmark-unique`, which rule 2
  // caught the first time it traversed these screens.
  return (
    <aside className="sidebar" aria-label="Workspace">
      <div className="ws">
        <div className="glyph" aria-hidden="true">
          I
        </div>
        <b>InReach</b>
      </div>

      <nav className="nav" aria-label="Screens">
        <Link to="/">
          <PeopleIcon />
          People
          <span className="n mono">{counts.people ?? '—'}</span>
        </Link>
        <Link to="/review">
          <ReviewIcon />
          Review
          <span className="n mono">{counts.review ?? '—'}</span>
        </Link>
        <Link to="/outbox">
          <SentIcon />
          Sent
          <span className="n mono">{counts.sent ?? '—'}</span>
        </Link>
      </nav>

      <div className="side-foot">
        <div className="lbl">
          <span>Today&rsquo;s room</span>
          <span className="mono">{room ? `${room.used} / ${room.ceiling}` : '—'}</span>
        </div>
        {/* Not a progress bar of work done: it is §7.6's warmup ceiling, and a
            full bar means the day is over whether or not the queue is empty. */}
        <div
          className="meter"
          role="meter"
          aria-valuenow={room?.used ?? 0}
          aria-valuemin={0}
          aria-valuemax={room?.ceiling ?? 0}
          aria-label="Sends used of today's warmup ceiling"
        >
          <span style={{ '--meter-fill': `${Math.round(fill * 100)}%` } as React.CSSProperties} />
        </div>
      </div>
    </aside>
  );
}
