/**
 * S5 — what left, what is waiting, and what nobody can account for.
 *
 * docs/16 builds S5 "slightly rougher" and says which part must work: the
 * branch that needs a person. Here that is `uncertain`.
 *
 * §9.3's dashboard number 6 is that `uncertain` must be zero, and §7.10 says
 * an uncertain row is never retried automatically — "a send whose outcome the
 * system cannot determine is not a send to try again". So the only way such a
 * row ever leaves is a human verdict through `POST /outbox/{id}/adjudicate`,
 * and that is the one interaction on this screen that gets a banner rather
 * than a table cell. A number that must be zero, shown as one state among
 * seven, is a number nobody looks at.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { Pill } from '../../components/atoms';
import { useToast } from '../../components/Toast';
import { api } from '../../lib/api/client';
import type { OutboxRow } from '../../lib/api/schema';
import { ago, shortDate } from '../../lib/format';
import { useKeymap } from '../../lib/keyboard/useKeymap';

const TONE: Record<string, 'ok' | 'warn' | 'danger' | 'quiet'> = {
  sent: 'ok',
  queued: 'quiet',
  leased: 'quiet',
  bounced: 'danger',
  failed: 'danger',
  suppressed: 'warn',
  uncertain: 'warn',
};

export function OutboxScreen(): React.ReactNode {
  const say = useToast();
  const client = useQueryClient();
  const [only, setOnly] = useState<string | undefined>(undefined);

  const query = useQuery({
    queryKey: ['outbox', only],
    queryFn: () => api.outbox(only),
    // The outbox changes without the user: a tick claims a row every 20
    // minutes (§7.2). Polling at a minute is cheap and means the screen is
    // never confidently wrong about what has been sent.
    refetchInterval: 60_000,
  });

  const adjudicate = useMutation({
    mutationFn: (input: { id: string; verdict: 'delivered' | 'not_delivered' }) =>
      api.adjudicate(input.id, input.verdict, 'adjudicated from S5', `adj:${input.id}`),
    onSuccess: () => {
      say('Recorded. The row leaves `uncertain` and is never retried silently.');
      void client.invalidateQueries({ queryKey: ['outbox'] });
    },
    onError: (error: Error) => say(error.message),
  });

  useKeymap('s5-outbox', {
    u: {
      label: 'Only the uncertain',
      run: () => setOnly((was) => (was === 'uncertain' ? undefined : 'uncertain')),
    },
    a: {
      label: 'All states',
      run: () => setOnly(undefined),
    },
  });

  if (query.isError) {
    return (
      <div className="empty">
        <h2>The outbox did not load</h2>
        <p>{(query.error as Error).message}</p>
      </div>
    );
  }
  if (!query.data) {
    return (
      <div className="empty">
        <h2>Reading the outbox</h2>
      </div>
    );
  }

  const { messages, counts, needs_adjudication: needs } = query.data;

  return (
    <div className="outbox">
      <div className={needs > 0 ? 'banner' : 'banner banner--ok'} role="status">
        <span className="grow">
          {needs > 0
            ? `${needs} message${needs === 1 ? '' : 's'} with no determinable outcome. ` +
              'Nothing retries them: §7.10 asks you.'
            : 'Nothing uncertain. Every row has an outcome.'}
        </span>
        {needs > 0 ? (
          <button type="button" className="btn btn--secondary" onClick={() => setOnly('uncertain')}>
            Show them
          </button>
        ) : null}
      </div>

      <div className="chips">
        <button
          type="button"
          className="chip"
          aria-pressed={only === undefined}
          onClick={() => setOnly(undefined)}
        >
          all
        </button>
        {Object.entries(counts)
          .sort(([a], [b]) => a.localeCompare(b))
          .map(([state, n]) => (
            <button
              type="button"
              className="chip"
              key={state}
              aria-pressed={only === state}
              onClick={() => setOnly(only === state ? undefined : state)}
            >
              {state} {n}
            </button>
          ))}
      </div>

      <table className="table">
        <caption className="visually-hidden">
          Every message this account has queued, with its outcome
        </caption>
        <thead>
          <tr>
            <th scope="col">To</th>
            <th scope="col">Subject</th>
            <th scope="col">State</th>
            <th scope="col">Attempts</th>
            <th scope="col">When</th>
            <th scope="col">Outcome</th>
          </tr>
        </thead>
        <tbody>
          {messages.map((row) => (
            <tr key={row.outbox_id}>
              <td>
                <b>{row.person ?? row.recipient}</b>
                <div>{row.recipient}</div>
              </td>
              <td>{row.subject ?? '—'}</td>
              <td>
                <Pill tone={TONE[row.state] ?? 'quiet'}>{row.state}</Pill>
              </td>
              <td className="num">{row.attempts}</td>
              <td className="num">
                {row.sent_at ? ago(row.sent_at) : `queued ${shortDate(row.created_at)}`}
              </td>
              <td>{outcome(row, adjudicate.mutate, adjudicate.isPending)}</td>
            </tr>
          ))}
          {messages.length === 0 ? (
            <tr>
              <td colSpan={6}>Nothing in this state.</td>
            </tr>
          ) : null}
        </tbody>
      </table>
    </div>
  );
}

function outcome(
  row: OutboxRow,
  decide: (input: { id: string; verdict: 'delivered' | 'not_delivered' }) => void,
  busy: boolean,
): React.ReactNode {
  if (row.state === 'uncertain') {
    return (
      <span className="trail">
        <button
          type="button"
          className="btn btn--secondary"
          disabled={busy}
          onClick={() => decide({ id: row.outbox_id, verdict: 'delivered' })}
        >
          It arrived
        </button>
        <button
          type="button"
          className="btn btn--ghost"
          disabled={busy}
          onClick={() => decide({ id: row.outbox_id, verdict: 'not_delivered' })}
        >
          It did not
        </button>
      </span>
    );
  }
  if (row.bounce_class) {
    return (
      <span>
        {row.bounce_class}
        {row.dsn_status ? ` · ${row.dsn_status}` : ''}
      </span>
    );
  }
  if (row.last_error) return <span>{row.last_error}</span>;
  if (row.not_before) return <span>not before {shortDate(row.not_before)}</span>;
  return <span>—</span>;
}
