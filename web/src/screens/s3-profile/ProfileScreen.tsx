/**
 * S3 — a founder's profile. docs/16: "the timeline is the spine".
 *
 * Three things this screen does that a profile page usually does not, each
 * because the data model can back it:
 *
 * - **The overlap is drawn, not claimed.** Their affiliations and your dated
 *   résumé lines share one year axis, and where an employer matches the
 *   shared months are measured. "You both worked at Jodo" can be wrong; two
 *   bars that visibly do or do not meet can be checked in a glance. The
 *   pairing of your employers with their dates is `rank.employment`, the
 *   same one the warrant axis scores, so the screen cannot draw an overlap
 *   the ranking did not count.
 * - **An ended affiliation is drawn as ended.** That is the letter docs/16
 *   says this screen prevents: congratulating someone on a company they left.
 * - **An abstention is shown as `⊘`, not omitted.** "No careers page" is why
 *   an axis is missing, and that is the difference between a thin profile and
 *   a bad one.
 *
 * The bars are drawn against the response's `as_of`, the server's date, not
 * the browser's clock: the reading is the server's, and a story drawn against
 * "today" would photograph differently every morning.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import { useCallback } from 'react';
import { Meter, Pill } from '../../components/atoms';
import { Refusal } from '../../components/Refusal';
import { useToast } from '../../components/Toast';
import { api } from '../../lib/api/client';
import type { Axis, PersonResponse, TimelineFact } from '../../lib/api/schema';
import { initials } from '../../lib/format';
import { useKeymap } from '../../lib/keyboard/useKeymap';

const AXES: { key: 'fit' | 'warrant' | 'receptivity'; label: string }[] = [
  { key: 'fit', label: 'Fit' },
  { key: 'warrant', label: 'Warrant' },
  { key: 'receptivity', label: 'Receptivity' },
];

function year(iso: string | null): number | null {
  if (!iso) return null;
  const y = Number(iso.slice(0, 4));
  return Number.isFinite(y) ? y : null;
}

/** Fractional years, so a bar starting in April starts a quarter of the way in. */
function at(iso: string): number {
  const d = new Date(`${iso.slice(0, 10)}T00:00:00Z`);
  const start = Date.UTC(d.getUTCFullYear(), 0, 1);
  const end = Date.UTC(d.getUTCFullYear() + 1, 0, 1);
  return d.getUTCFullYear() + (d.getTime() - start) / (end - start);
}

function span(from: string | null, to: string | null): string {
  const a = year(from);
  if (a === null) return 'dates not given';
  if (!to) return `${a}–now`;
  const b = year(to);
  return b === null || b === a ? `${a}` : `${a}–${b}`;
}

interface Bar {
  id: string;
  who: 'them' | 'you';
  label: string;
  detail: string;
  from: string | null;
  to: string | null;
  ended: boolean;
}

function Timeline({ person }: { person: PersonResponse }): React.ReactNode {
  const firstName = person.person.name.split(' ')[0] ?? person.person.name;
  const bars: Bar[] = [
    ...person.affiliations.map((a, i) => ({
      id: `them-${i}`,
      who: 'them' as const,
      label: [a.company, a.role].filter(Boolean).join(' · '),
      detail: a.current ? span(a.from, null) : `${span(a.from, a.to)} · ended`,
      from: a.from,
      to: a.to,
      ended: !a.current,
    })),
    ...person.yours.map((y, i) => ({
      id: `you-${i}`,
      who: 'you' as const,
      label: y.employer,
      detail: y.from ? (y.period ?? span(y.from, y.to)) : 'no dates on your résumé',
      from: y.from,
      to: y.to,
      ended: y.to !== null,
    })),
  ];
  const now = at(person.as_of);
  const starts = bars
    .map((b) => (b.from ? at(b.from) : null))
    .filter((v): v is number => v !== null);
  const first = Math.floor(Math.min(now - 3, ...starts));
  const last = Math.ceil(now + 0.001);
  const range = Math.max(1, last - first);
  const step = range > 12 ? 4 : range > 6 ? 2 : 1;
  const ticks: number[] = [];
  for (let y = first; y <= last; y += step) ticks.push(y);

  const place = (bar: Bar): React.CSSProperties | null => {
    if (!bar.from) return null;
    const lo = Math.max(first, at(bar.from));
    const hi = Math.min(now, bar.to ? at(bar.to) : now);
    return {
      '--bar-left': `${((lo - first) / range) * 100}%`,
      '--bar-width': `${(Math.max(hi - lo, 0.02) / range) * 100}%`,
    } as React.CSSProperties;
  };

  return (
    <div className="timeline">
      <div className="tl-axis" aria-hidden="true">
        {ticks.map((t) => (
          <span key={t} style={{ '--tick': `${((t - first) / range) * 100}%` } as React.CSSProperties}>
            {t}
          </span>
        ))}
      </div>
      <ol className="tl-rows">
        {bars.map((bar) => {
          const style = place(bar);
          return (
            <li key={bar.id} className={`tl-row tl-row--${bar.who}`} data-ended={bar.ended ? '1' : '0'}>
              <span className="tl-who">{bar.who === 'you' ? 'You' : firstName}</span>
              <span className="tl-track">
                <span className="tl-label">
                  {bar.label}
                  <span className="tl-detail"> · {bar.detail}</span>
                </span>
                <span className="tl-lane" aria-hidden="true">
                  {style ? <span className="tl-bar" style={style} /> : null}
                </span>
              </span>
            </li>
          );
        })}
      </ol>
      {person.overlaps.length > 0 ? (
        <p className="tl-overlap">
          {person.overlaps
            .map((o) => `You overlapped at ${o.company} for ${o.months} month${o.months === 1 ? '' : 's'}`)
            .join('; ')}
          .
        </p>
      ) : person.yours.length > 0 ? (
        <p className="tl-overlap tl-overlap--none">No shared employer with dates that meet.</p>
      ) : null}
    </div>
  );
}

function AxisBlock({ label, axis }: { label: string; axis: Axis }): React.ReactNode {
  return (
    <div className="why-axis">
      <div className="check">
        <span className="k">{label}</span>
        <span className="v">{axis.abstained ? '⊘' : (axis.value ?? 0).toFixed(2)}</span>
      </div>
      <Meter value={axis.value} label={label} />
      <ul className="why-list">
        {axis.reasons.map((r) => (
          <li key={`${r.fact_id}-${r.text}`}>▸ {r.text}</li>
        ))}
        {axis.abstained || (axis.reasons.length === 0 && axis.note) ? (
          <li className="why-none">⊘ {axis.note ?? 'nothing to go on'}</li>
        ) : null}
      </ul>
    </div>
  );
}

function factText(fact: TimelineFact): string {
  if (fact.text) return fact.text;
  const value = (fact.object as { value?: unknown } | null)?.value;
  return `${fact.predicate.replaceAll('_', ' ')}${value === undefined ? '' : `: ${String(value)}`}`;
}

function host(url: string | null): string {
  if (!url) return '';
  try {
    return new URL(url).host.replace(/^www\./, '');
  } catch {
    return url;
  }
}

export function ProfileScreen({ personId }: { personId: string }): React.ReactNode {
  const say = useToast();
  const navigate = useNavigate();
  const client = useQueryClient();
  const query = useQuery({ queryKey: ['person', personId], queryFn: () => api.person(personId) });
  const person = query.data;

  const draft = useCallback(async () => {
    if (!person) return;
    if (person.draft) {
      void navigate({ to: '/draft/$draftId', params: { draftId: person.draft.draft_id } });
      return;
    }
    if (!person.address) {
      say(`No address found for ${person.person.name}, so there is nobody to write to yet`);
      return;
    }
    try {
      await api.fill({ count: 1, person_ids: [personId] }, `fill:${personId}`);
      say(`Queued a draft for ${person.person.name}`);
      void client.invalidateQueries({ queryKey: ['person', personId] });
    } catch (error) {
      say(error instanceof Error ? error.message : 'Could not queue a draft');
    }
  }, [person, personId, navigate, say, client]);

  useKeymap('s3-profile', {
    d: { label: person?.draft ? 'Open draft' : 'Write a draft', run: () => void draft() },
    b: { label: 'Back to the list', run: () => void navigate({ to: '/' }) },
  });

  if (query.isError) return <Refusal error={query.error} noun="profile" />;
  if (!person) {
    return (
      <div className="empty">
        <h2>Opening</h2>
      </div>
    );
  }

  const { company, address, score } = person;
  const facts = person.timeline.slice(0, 40);

  return (
    <div className="profile">
      <div className="profile-head">
        <div className="avatar avatar--lg" aria-hidden="true">
          {initials(person.person.name)}
        </div>
        <div className="grow">
          <h1 className="nm">{person.person.name}</h1>
          <div className="rl">
            {[person.person.role, company?.name, company?.hq_city].filter(Boolean).join(' · ')}
          </div>
        </div>
        <div className="profile-addr">
          <span className="mono">{address?.address ?? 'No address found'}</span>
          {address ? <Pill tone={address.sendable ? 'ok' : 'warn'}>{address.status}</Pill> : null}
        </div>
      </div>

      {company?.description ? <p className="profile-about">{company.description}</p> : null}

      <section className="block" aria-labelledby="s3-timeline">
        <div className="block-head">
          <h2 id="s3-timeline">Timeline</h2>
          <span className="n">theirs above, yours below</span>
        </div>
        <Timeline person={person} />
      </section>

      <section className="block" aria-labelledby="s3-why">
        <div className="block-head">
          <h2 id="s3-why">Why this person</h2>
          {score ? <span className="n mono">{score.blended.toFixed(2)} blended</span> : null}
        </div>
        {score ? (
          <div className="why">
            {AXES.map(({ key, label }) => (
              <AxisBlock key={key} label={label} axis={score[key]} />
            ))}
          </div>
        ) : (
          <p className="check">
            <span className="k">Paste a résumé first — there is nobody to score them against.</span>
          </p>
        )}
      </section>

      <section className="block" aria-labelledby="s3-facts">
        <div className="block-head">
          <h2 id="s3-facts">What the ledger holds</h2>
          <span className="n">
            {person.timeline.length} fact{person.timeline.length === 1 ? '' : 's'}
          </span>
        </div>
        <table className="table">
          <thead>
            <tr>
              <th scope="col">Since</th>
              <th scope="col">Fact</th>
              <th scope="col">Source</th>
            </tr>
          </thead>
          <tbody>
            {facts.map((fact) => (
              <tr
                key={fact.fact_id}
                data-state={fact.retracted ? 'retracted' : fact.live ? 'live' : 'ended'}
              >
                <td className="num">{fact.valid_from?.slice(0, 10) ?? '—'}</td>
                <td>
                  {fact.retracted ? <s>{factText(fact)}</s> : factText(fact)}
                  {fact.retracted ? ' · retracted' : fact.live ? '' : ' · no longer true'}
                </td>
                <td>
                  {fact.source_url ? (
                    <a href={fact.source_url} target="_blank" rel="noreferrer noopener">
                      {host(fact.source_url)}
                    </a>
                  ) : (
                    '—'
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <div className="profile-actions">
        <button
          type="button"
          className="btn btn--secondary btn--lg"
          onClick={() => void navigate({ to: '/' })}
        >
          Back to the list
        </button>
        <button type="button" className="btn btn--primary btn--lg" onClick={() => void draft()}>
          {person.draft ? 'Open draft' : 'Write a draft'}
        </button>
      </div>
    </div>
  );
}
