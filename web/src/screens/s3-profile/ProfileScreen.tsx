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
 * - **An abstention is said, not omitted.** "Nothing dated on record" is why
 *   an axis is missing, and that is the difference between a thin profile and
 *   a bad one.
 * - **A start date nobody published is not drawn.** When the source named the
 *   role but not when it began, the API says so (`from_known: false`) and the
 *   row reads "start date not known" instead of a bar that starts the day the
 *   page was read.
 *
 * The bars are drawn against the response's `as_of`, the server's date, not
 * the browser's clock: the reading is the server's, and a story drawn against
 * "today" would photograph differently every morning.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate } from '@tanstack/react-router';
import { useCallback, useState } from 'react';
import { Meter, Pill } from '../../components/atoms';
import { Refusal } from '../../components/Refusal';
import { useToast } from '../../components/Toast';
import { api } from '../../lib/api/client';
import type { Axis, PersonResponse, TimelineFact } from '../../lib/api/schema';
import { initials, longDate } from '../../lib/format';

const AXES: { key: 'fit' | 'warrant' | 'receptivity'; label: string; none: string }[] = [
  { key: 'fit', label: 'Fit with your résumé', none: 'Nothing in common found yet' },
  { key: 'warrant', label: 'Something to write about', none: 'No shared history found' },
  { key: 'receptivity', label: 'A good moment to write', none: 'Nothing dated on record yet' },
];

/** What the header button does once a draft exists, by the draft's state. */
const DRAFT_ACTION: Record<string, string> = {
  generating: 'Writing…',
  gating: 'Writing…',
  review: 'Open draft',
  held: 'Open draft',
  approved: 'Open letter',
  sent: 'Open letter',
  rejected: 'Why no letter?',
};

/** How sure the address is, as a person would say it. */
const ADDRESS_STATUS: Record<string, string> = {
  confirmed: 'Confirmed',
  inferred: 'Likely',
  guessed: 'Guessed',
};

/** The axis notes arrive as lower-case clauses; a list item is a sentence. */
function sentence(text: string): string {
  const trimmed = text.trim();
  return trimmed ? trimmed[0]!.toUpperCase() + trimmed.slice(1) : trimmed;
}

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
    ...person.affiliations.map((a, i) => {
      const known = a.from_known !== false;
      return {
        id: `them-${i}`,
        who: 'them' as const,
        label: [a.company, a.role].filter(Boolean).join(' · '),
        detail: known
          ? a.current
            ? span(a.from, null)
            : `${span(a.from, a.to)} · ended`
          : a.current
            ? 'start date not known'
            : 'start date not known · ended',
        from: known ? a.from : null,
        to: a.to,
        ended: !a.current,
      };
    }),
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

function AxisBlock({
  label,
  none,
  axis,
}: {
  label: string;
  none: string;
  axis: Axis;
}): React.ReactNode {
  const empty = axis.abstained || axis.reasons.length === 0;
  return (
    <div className="why-axis">
      <div className="why-label">{label}</div>
      <Meter value={axis.value} label={label} />
      <ul className="why-list">
        {axis.reasons.map((r) => (
          <li key={`${r.fact_id}-${r.text}`}>{r.text}</li>
        ))}
        {empty ? (
          <li className="why-none">
            {axis.abstained || !axis.note ? none : sentence(axis.note)}
          </li>
        ) : null}
      </ul>
    </div>
  );
}

function factText(fact: TimelineFact): string {
  if (fact.text) return fact.text;
  const value = (fact.object as { value?: unknown } | null)?.value;
  return sentence(`${fact.predicate.replaceAll('_', ' ')}${value === undefined ? '' : `: ${String(value)}`}`);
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
  const [asked, setAsked] = useState(false);
  const query = useQuery({
    queryKey: ['person', personId],
    queryFn: () => api.person(personId),
    // Once a draft has been asked for, look again until it exists, so the
    // button turns into "Open draft" without a reload.
    refetchInterval: (q) => (asked && !q.state.data?.draft ? 4000 : false),
  });
  const person = query.data;

  const draft = useCallback(async () => {
    if (!person) return;
    if (person.draft) {
      void navigate({ to: '/draft/$draftId', params: { draftId: person.draft.draft_id } });
      return;
    }
    try {
      setAsked(true);
      await api.fill({ count: 1, person_ids: [personId] }, `fill:${personId}`);
      say(`Writing a letter to ${person.person.name}. It will be ready to review in a moment.`);
      void client.invalidateQueries({ queryKey: ['queue'] });
      void client.invalidateQueries({ queryKey: ['person', personId] });
    } catch (error) {
      setAsked(false);
      say(error instanceof Error ? error.message : 'The draft could not be started');
    }
  }, [person, personId, navigate, say, client]);

  if (query.isError && !query.data) return <Refusal error={query.error} noun="founder" />;
  if (!person) {
    return (
      <div className="empty">
        <h2>Opening</h2>
      </div>
    );
  }

  const { company, address, score } = person;
  const facts = person.timeline.slice(0, 40);
  const writing = asked && !person.draft;

  return (
    <div className="profile">
      <Link to="/" className="back-link">
        <svg aria-hidden="true" viewBox="0 0 16 16" width="14" height="14">
          <path
            d="M10 3.5 5.5 8l4.5 4.5"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.5"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
        People
      </Link>
      <div className="profile-head">
        <div className="avatar avatar--lg" aria-hidden="true">
          {initials(person.person.name)}
        </div>
        <div className="grow">
          <h1 className="nm">{person.person.name}</h1>
          <div className="rl">
            {[person.person.role, company?.name, company?.hq_city].filter(Boolean).join(' · ')}
          </div>
          <div className="profile-addr">
            {address ? (
              <>
                <span className="mono">{address.address}</span>
                <span
                  title={
                    address.sendable
                      ? undefined
                      : 'A guess from the company’s address pattern. A letter can be written now and is only sent once the address is confirmed.'
                  }
                >
                  <Pill tone={address.sendable ? 'ok' : 'warn'}>
                    {ADDRESS_STATUS[address.status] ?? address.status} address
                  </Pill>
                </span>
              </>
            ) : (
              <span>No email address found yet</span>
            )}
          </div>
        </div>
        <button
          type="button"
          className={`btn btn--lg ${
            person.draft?.state === 'rejected' ? 'btn--secondary' : 'btn--primary'
          }`}
          onClick={() => void draft()}
          disabled={writing || (!person.draft && !address)}
          title={!person.draft && !address ? 'There is no address to write to yet' : undefined}
        >
          {person.draft
            ? (DRAFT_ACTION[person.draft.state] ?? 'Open draft')
            : writing
              ? 'Writing…'
              : 'Write a draft'}
        </button>
      </div>

      {company?.description ? <p className="profile-about">{company.description}</p> : null}

      <section className="block" aria-labelledby="s3-why">
        <div className="block-head">
          <h2 id="s3-why">Why this person</h2>
        </div>
        {score ? (
          <div className="why">
            {AXES.map(({ key, label, none }) => (
              <AxisBlock key={key} label={label} none={none} axis={score[key]} />
            ))}
          </div>
        ) : (
          <p className="quiet">
            <Link to="/intake">Add your résumé</Link> to see how {person.person.name} fits with
            you.
          </p>
        )}
      </section>

      <section className="block" aria-labelledby="s3-timeline">
        <div className="block-head">
          <h2 id="s3-timeline">Timeline</h2>
          <span className="n">theirs above, yours below</span>
        </div>
        <Timeline person={person} />
      </section>

      <section className="block" aria-labelledby="s3-facts">
        <div className="block-head">
          <h2 id="s3-facts">What InReach knows</h2>
          <span className="n">
            {person.timeline.length} fact{person.timeline.length === 1 ? '' : 's'}, each with its
            source
          </span>
        </div>
        <table className="table">
          <thead>
            <tr>
              <th scope="col">Since</th>
              <th scope="col">What</th>
              <th scope="col">Source</th>
            </tr>
          </thead>
          <tbody>
            {facts.map((fact) => (
              <tr
                key={fact.fact_id}
                data-state={fact.retracted ? 'retracted' : fact.live ? 'live' : 'ended'}
              >
                <td className="date">{longDate(fact.valid_from)}</td>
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
    </div>
  );
}
