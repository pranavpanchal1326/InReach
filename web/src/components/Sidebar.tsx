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

function MailboxIcon(): React.ReactNode {
  return (
    <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" aria-hidden="true">
      <rect x="1.8" y="3.4" width="12.4" height="9.2" rx="1.4" />
      <path d="M2.2 4.6 8 9l5.8-4.4" />
    </svg>
  );
}

function SettingsIcon(): React.ReactNode {
  return (
    <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" aria-hidden="true">
      <circle cx="8" cy="8" r="2.1" />
      <path d="M8 1.9v1.5M8 12.6v1.5M1.9 8h1.5M12.6 8h1.5M3.7 3.7l1 1M11.3 11.3l1 1M12.3 3.7l-1 1M4.7 11.3l-1 1" />
    </svg>
  );
}

function ResumeIcon(): React.ReactNode {
  return (
    <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" aria-hidden="true">
      <path d="M4 1.8h5l3 3v9.4H4z" />
      <path d="M9 1.8v3h3M5.8 8.4h4.4M5.8 10.8h3" />
    </svg>
  );
}

export interface Counts {
  people: number | null;
  review: number | null;
  sent: number | null;
  /** How many mailboxes are connected. Zero means nothing can send. */
  mailboxes: number | null;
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
        {/* The site's mark: a line that rises to a point, the letter reaching its reader. */}
        <div className="glyph" aria-hidden="true">
          <svg width="14" height="10" viewBox="0 0 30 18" fill="none">
            <path d="M2 14h13.5c3.4 0 4.6-8.6 8.4-8.6" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" />
            <circle cx="25.2" cy="5.2" r="3.4" fill="currentColor" />
          </svg>
        </div>
        <b>InReach</b>
      </div>

      <nav className="nav" aria-label="Screens">
        <Link to="/">
          <PeopleIcon />
          <span className="nav__label">People</span>
          <span className="n mono">{counts.people ?? '—'}</span>
        </Link>
        <Link to="/review">
          <ReviewIcon />
          <span className="nav__label">Review</span>
          <span className="n mono">{counts.review ?? '—'}</span>
        </Link>
        <Link to="/outbox">
          <SentIcon />
          <span className="nav__label">Sent</span>
          <span className="n mono">{counts.sent ?? '—'}</span>
        </Link>
        {/* S0. Last, because it is the screen you use once and then forget —
            but it is in the nav rather than behind a settings menu, because
            when no mailbox is connected nothing sends and this is where that
            is fixed. The count is mailboxes, so "0" is the warning. */}
        {/* S1, beside the mailbox: the two things a new account must do
            before anything else works, in the order they must be done. */}
        <Link to="/intake">
          <ResumeIcon />
          <span className="nav__label">Résumé</span>
        </Link>
        <Link to="/connect">
          <MailboxIcon />
          <span className="nav__label">Mailbox</span>
          <span className="n mono">{counts.mailboxes ?? '—'}</span>
        </Link>
        {/* S8. No count: there is nothing countable about settings, and a
            dash in that column would read as a number that failed to load. */}
        <Link to="/settings">
          <SettingsIcon />
          <span className="nav__label">Settings</span>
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
