/**
 * The small ones: Kbd, Meter, Pill, Signal.
 *
 * One file rather than four directories. §6.2's shape is "components/ C1–C30,
 * one directory each", and that is right for a component with its own CSS,
 * test and story; it is ceremony for a `<span>` that renders a token. These
 * four have no CSS of their own — every rule they use is in `app.css`,
 * ported from the prototype — so splitting them would create twelve files
 * holding nothing.
 */

import { keyLabel } from '../lib/format';

/** A key combination, as the status bar and palette draw it. */
export function Kbd({ combo }: { combo: string }): React.ReactNode {
  return (
    <>
      {keyLabel(combo).map((part, at) => (
        // eslint-disable-next-line react/no-array-index-key
        <span className="kbd" key={`${combo}-${at}`}>
          {part}
        </span>
      ))}
    </>
  );
}

/**
 * A 0–1 bar, or nothing at all.
 *
 * `value === null` is §7.7's abstention and renders an em dash rather than an
 * empty bar: an empty bar is a measurement of zero, and the whole point of
 * the abstention is that no measurement was made.
 */
export function Meter({
  value,
  accent = true,
  label,
}: {
  value: number | null;
  accent?: boolean;
  label: string;
}): React.ReactNode {
  if (value === null) {
    return (
      <span className="abstained" title={`${label}: not scored`} aria-label={`${label}: not scored`}>
        —
      </span>
    );
  }
  const pct = `${Math.round(Math.max(0, Math.min(1, value)) * 100)}%`;
  return (
    <div
      className={accent ? 'meter meter--accent' : 'meter'}
      role="meter"
      aria-valuenow={Number(value.toFixed(2))}
      aria-valuemin={0}
      aria-valuemax={1}
      aria-label={label}
    >
      <span style={{ '--meter-fill': pct } as React.CSSProperties} />
    </div>
  );
}

export function Pill({
  tone = 'quiet',
  dot = false,
  live = false,
  children,
}: {
  tone?: 'quiet' | 'ok' | 'warn' | 'danger';
  dot?: boolean;
  live?: boolean;
  children: React.ReactNode;
}): React.ReactNode {
  return (
    // §6.5: "Status pills use role="status" where they change live."
    <span className={`pill pill--${tone}`} {...(live ? { role: 'status' } : {})}>
      {dot ? <i /> : null}
      {children}
    </span>
  );
}

/**
 * §5.2's signal strip: "80px, a 90-day axis".
 *
 * Bars, not a line. A line implies a continuous quantity between samples and
 * the data is a count per bucket; bars say "this bucket, that many" and
 * nothing in between. The last bucket is accented because the question the
 * strip answers is *is this company in motion now*, and `now` is the bucket
 * on the right.
 */
export function Signal({
  series,
  days,
  label,
}: {
  series: number[];
  days: number;
  label: string;
}): React.ReactNode {
  const max = Math.max(1, ...series);
  const total = series.reduce((a, b) => a + b, 0);
  const n = Math.max(1, series.length);
  const gap = 1;
  const width = 80;
  const height = 18;
  const bar = (width - gap * (n - 1)) / n;
  return (
    <svg
      className="signal"
      viewBox={`0 0 ${width} ${height}`}
      role="img"
      aria-label={
        total === 0
          ? `${label}: no activity in ${days} days`
          : `${label}: ${total} events in ${days} days`
      }
    >
      {series.map((value, at) => {
        const h = value === 0 ? 1 : Math.max(1, (value / max) * height);
        return (
          <g className={at === n - 1 && value > 0 ? 'live' : undefined} key={`${label}-${at}`}>
            <rect x={at * (bar + gap)} y={height - h} width={bar} height={h} rx={0.5} />
          </g>
        );
      })}
    </svg>
  );
}
