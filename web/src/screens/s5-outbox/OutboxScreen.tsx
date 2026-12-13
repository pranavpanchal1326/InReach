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
 *
 * **Replies sit above the letters**, because a reply is what the letters were
 * for. One row per conversation from `GET /threads`, the one nobody could
 * classify first; and the reply rate is drawn as counts with the server's
 * caveat until enough letters have gone for a ratio to mean anything — a
 * percentage over twelve letters is noise dressed as a result.
 *
 * **A queued letter can be withdrawn** (docs/23 P1.9): the approval is taken
 * back, the draft returns to review, and nothing will claim the row. Once a
 * tick has leased it the server refuses, because it may already have left.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useState } from 'react';
import { Pill } from '../../components/atoms';
import { Refusal } from '../../components/Refusal';
import { useToast } from '../../components/Toast';
import { api } from '../../lib/api/client';
import type { OutboxRow, ThreadsResponse } from '../../lib/api/schema';
import { ago, percent, shortDate } from '../../lib/format';

/** A letter's state, as a person would say it. */
const STATE: Record<string, string> = {
  queued: 'Queued',
  leased: 'Sending',
  sent: 'Sent',
  bounced: 'Bounced',
  failed: 'Failed',
  suppressed: 'Blocked',
  uncertain: 'Not sure it arrived',
  withdrawn: 'Taken back',
};

const TONE: Record<string, 'ok' | 'warn' | 'danger' | 'quiet'> = {
  sent: 'ok',
  queued: 'quiet',
  leased: 'quiet',
  bounced: 'danger',
  failed: 'danger',
  suppressed: 'warn',
  uncertain: 'warn',
  withdrawn: 'quiet',
};

/** The reply classes, as a reader says them. `replies/classify.py::CLASSES`. */
const REPLY: Record<string, { label: string; tone: 'ok' | 'warn' | 'danger' | 'quiet' }> = {
  positive: { label: 'interested', tone: 'ok' },
  referral: { label: 'referred you on', tone: 'ok' },
  later: { label: 'later', tone: 'quiet' },
  decline: { label: 'declined', tone: 'quiet' },
  auto_reply: { label: 'auto-reply', tone: 'quiet' },
  bounce: { label: 'bounced', tone: 'danger' },
  unclear: { label: 'unclear — needs you', tone: 'warn' },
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

  const threads = useQuery({
    queryKey: ['threads'],
    queryFn: () => api.threads(),
    refetchInterval: 60_000,
  });

  const withdraw = useMutation({
    mutationFn: (outboxId: string) => api.withdraw(outboxId),
    onSuccess: (result) => {
      say(`Taken back. The letter to ${result.recipient} will not be sent, and its draft is back in Review.`);
      void client.invalidateQueries({ queryKey: ['outbox'] });
      void client.invalidateQueries({ queryKey: ['queue'] });
    },
    onError: (error: Error) => say(error.message),
  });

  const adjudicate = useMutation({
    mutationFn: (input: { id: string; verdict: 'delivered' | 'not_delivered' }) =>
      api.adjudicate(input.id, input.verdict, 'adjudicated from S5', `adj:${input.id}`),
    onSuccess: () => {
      say('Recorded. That letter will not be retried without you.');
      void client.invalidateQueries({ queryKey: ['outbox'] });
    },
    onError: (error: Error) => say(error.message),
  });


  if (query.isError && !query.data) return <Refusal error={query.error} noun="outbox" />;
  if (!query.data) {
    return (
      <div className="empty">
        <h2>Opening your letters</h2>
      </div>
    );
  }

  const { messages, counts, needs_adjudication: needs } = query.data;
  const total = Object.values(counts).reduce((sum, n) => sum + n, 0);

  if (total === 0 && only === undefined) {
    return (
      <div className="empty">
        <h2>Nothing sent yet</h2>
        <p>Letters you approve appear here, with what happened to each and any replies.</p>
        <Link to="/review" className="btn btn--secondary">
          Go to Review
        </Link>
      </div>
    );
  }

  return (
    <div className="outbox">
      {needs > 0 ? (
        <div className="banner" role="status">
          <span className="grow">
            {needs === 1
              ? 'InReach could not tell whether one letter arrived. '
              : `InReach could not tell whether ${needs} letters arrived. `}
            They are never retried on their own; tell it what happened.
          </span>
          <button type="button" className="btn btn--secondary" onClick={() => setOnly('uncertain')}>
            Show {needs === 1 ? 'it' : 'them'}
          </button>
        </div>
      ) : null}

      <Replies data={threads.data} failed={threads.isError} />

      <h2 className="outbox-h">Letters</h2>
      <div className="chips">
        <button
          type="button"
          className="chip"
          aria-pressed={only === undefined}
          onClick={() => setOnly(undefined)}
        >
          All · {total}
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
              {STATE[state] ?? state} · {n}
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
                <Pill tone={TONE[row.state] ?? 'quiet'}>{STATE[row.state] ?? row.state}</Pill>
              </td>
              <td className="num">{row.attempts}</td>
              <td className="num">
                {row.sent_at ? ago(row.sent_at) : `Queued ${shortDate(row.created_at)}`}
              </td>
              <td>
                {row.state === 'queued' ? (
                  <button
                    type="button"
                    className="btn btn--ghost"
                    disabled={withdraw.isPending}
                    onClick={() => withdraw.mutate(row.outbox_id)}
                  >
                    Take back
                  </button>
                ) : (
                  outcome(row, adjudicate.mutate, adjudicate.isPending)
                )}
              </td>
            </tr>
          ))}
          {messages.length === 0 ? (
            <tr>
              <td colSpan={6}>No letters in this state.</td>
            </tr>
          ) : null}
        </tbody>
      </table>
    </div>
  );
}

function Replies({
  data,
  failed,
}: {
  data: ThreadsResponse | undefined;
  failed: boolean;
}): React.ReactNode {
  if (failed) {
    return (
      <section className="replies" aria-labelledby="s5-replies">
        <h2 id="s5-replies" className="outbox-h">Replies</h2>
        <p className="replies-rate">Replies could not be read just now; the letters below are current.</p>
      </section>
    );
  }
  if (!data) return null;
  const { threads, reply_rate: rate } = data;
  return (
    <section className="replies" aria-labelledby="s5-replies">
      <h2 id="s5-replies" className="outbox-h">
        Replies
      </h2>
      <p className="replies-rate">
        <b>{rate.replies}</b> {rate.replies === 1 ? 'reply' : 'replies'} to <b>{rate.sent}</b>{' '}
        {rate.sent === 1 ? 'letter' : 'letters'}
        {rate.earned ? ` · ${percent(rate.rate)} reply rate` : ''}
        {!rate.earned && rate.why_not_earned ? (
          <span className="replies-why"> · {rate.why_not_earned}</span>
        ) : null}
      </p>
      {threads.length === 0 ? (
        <p className="replies-rate">No replies yet. They appear here a few minutes after they arrive.</p>
      ) : (
        <ul className="threads">
          {threads.map((thread) => {
            const reply = thread.last_class ? REPLY[thread.last_class] : undefined;
            return (
              <li key={thread.thread_id} className="thread">
                <span className="grow">
                  <Link to="/person/$personId" params={{ personId: thread.person_id }}>
                    {thread.person_name}
                  </Link>
                  {thread.company_name ? <span className="thread-co"> · {thread.company_name}</span> : null}
                </span>
                <Pill tone={reply?.tone ?? 'quiet'}>
                  {reply?.label ?? (thread.inbound > 0 ? thread.last_class ?? 'replied' : 'no reply yet')}
                </Pill>
                {thread.referrals > 0 ? (
                  <span className="thread-meta">
                    {thread.referrals} referral{thread.referrals === 1 ? '' : 's'}
                  </span>
                ) : null}
                <span className="thread-meta num">{ago(thread.last_event_at)}</span>
              </li>
            );
          })}
        </ul>
      )}
    </section>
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
  if (row.not_before) return <span>Not before {shortDate(row.not_before)}</span>;
  return <span>—</span>;
}
