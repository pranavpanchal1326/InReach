/** Dates, counts and durations. §6.2's `lib/format/`. */

/** `en-IN` because the corpus is Indian founders and the user reads IST. */
const DATE = new Intl.DateTimeFormat('en-IN', { day: 'numeric', month: 'short' });

export function shortDate(iso: string | null): string {
  if (!iso) return '—';
  const at = new Date(iso);
  return Number.isNaN(at.getTime()) ? '—' : DATE.format(at);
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

/** `Mod+k` -> `⌘K` on Apple, `Ctrl K` elsewhere. For the status bar. */
export function keyLabel(key: string, apple = isApple()): string[] {
  return key.split('+').map((part) => {
    if (part === 'Mod') return apple ? '⌘' : 'Ctrl';
    if (part === 'Alt') return apple ? '⌥' : 'Alt';
    if (part === 'Shift') return apple ? '⇧' : 'Shift';
    if (part === 'Enter') return '⏎';
    if (part === 'Escape') return 'Esc';
    if (part === 'ArrowDown') return '↓';
    if (part === 'ArrowUp') return '↑';
    return part.length === 1 ? part.toUpperCase() : part;
  });
}

export function isApple(): boolean {
  if (typeof navigator === 'undefined') return false;
  return /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
}
