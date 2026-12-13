/** Dates, counts and durations. §6.2's `lib/format/`. */

/** `en-IN` because the corpus is Indian founders and the user reads IST. */
const DATE = new Intl.DateTimeFormat('en-IN', { day: 'numeric', month: 'short' });

export function shortDate(iso: string | null): string {
  if (!iso) return '—';
  const at = new Date(iso);
  return Number.isNaN(at.getTime()) ? '—' : DATE.format(at);
}

/** `13 Dec 2026`. Read in UTC, because the inputs are dates, not instants. */
const LONG = new Intl.DateTimeFormat('en-IN', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  timeZone: 'UTC',
});

export function longDate(iso: string | null): string {
  if (!iso) return '—';
  const at = new Date(iso.length === 10 ? `${iso}T00:00:00Z` : iso);
  return Number.isNaN(at.getTime()) ? '—' : LONG.format(at);
}

export function ago(iso: string | null, now: Date = new Date()): string {
  if (!iso) return '—';
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return '—';
  const days = Math.floor((now.getTime() - at.getTime()) / 86_400_000);
  if (days <= 0) return 'today';
  if (days === 1) return 'yesterday';
  if (days < 30) return `${days}d ago`;
  if (days < 365) return `${Math.floor(days / 30)}mo ago`;
  return `${Math.floor(days / 365)}y ago`;
}

/** A score, or an em dash for an abstention. Never 0 for "we did not look". */
export function score(value: number | null): string {
  return value === null ? '—' : value.toFixed(2);
}

export function percent(value: number | null): string {
  return value === null ? '—' : `${Math.round(value * 100)}%`;
}

export function initials(name: string): string {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase() ?? '')
    .join('');
}

export function words(text: string): number {
  return text.split(/\s+/).filter(Boolean).length;
}
