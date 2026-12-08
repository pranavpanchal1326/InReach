/**
 * The review queue: the drafts, not the candidates.
 *
 * S2 answers "who is worth a letter"; this answers "which letters are
 * waiting". They are different lists over different tables and docs/16's
 * sidebar has both. `queue_clear` is computed by the route rather than
 * inferred from an empty array, because an empty array also means "offset
 * past the end" — the design thesis's "Queue clear" has to mean the first
 * thing.
 */

import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { Pill } from '../../components/atoms';
import { api } from '../../lib/api/client';
import { isTelemetry } from '../../lib/api/gates';
import { ago } from '../../lib/format';

export function QueueScreen(): React.ReactNode {
  const query = useQuery({ queryKey: ['queue', 'review'], queryFn: () => api.queue('review') });

  if (query.isError) {
    return (
      <div className="empty">
        <h2>The queue did not load</h2>
        <p>{(query.error as Error).message}</p>
      </div>
    );
  }
  if (!query.data) {
    return (
      <div className="empty">
        <h2>Reading the queue</h2>
      </div>
    );
  }

  const { drafts, counts, queue_clear: clear } = query.data;

  if (clear) {
    return (
      <div className="empty">
        <h2>Queue clear</h2>
        <p>
          Nothing is waiting on you. {counts.sent ?? 0} sent, {counts.held ?? 0} held,{' '}
          {counts.rejected ?? 0} refused by a gate — the refusals are a verdict, not a backlog.
        </p>
        <Link to="/" className="btn btn--secondary">
          Find someone to write to
        </Link>
      </div>
    );
  }

  return (
    <div className="outbox">
      <table className="table">
        <caption className="visually-hidden">Drafts waiting for review</caption>
        <thead>
          <tr>
            <th scope="col">To</th>
            <th scope="col">Subject</th>
            <th scope="col">Facts</th>
            <th scope="col">Only for them</th>
            <th scope="col">Gate</th>
            <th scope="col">Written</th>
          </tr>
        </thead>
        <tbody>
          {drafts.map((row) => (
            <tr key={row.draft_id}>
              <td>
                <Link to="/draft/$draftId" params={{ draftId: row.draft_id }}>
                  <b>{row.recipient}</b>
                </Link>
                <div>{row.company ?? '—'}</div>
              </td>
              <td>{row.subject ?? '—'}</td>
              <td className="num">{row.bindings}</td>
              <td className="num">
                {row.only_for_them === null ? '—' : row.only_for_them.toFixed(2)}
              </td>
              <td>
                {/*
                  A telemetry gate can never be the reason: §8.10 measured
                  G3 and G4 inverted, so both always abstain and
                  `failed_gate` naming one is data the API cannot produce.
                  It was produced anyway — by this screen's own story
                  fixture, which drew a red G4 through two gate rules that
                  both certified it. Drawn neutrally rather than trusted,
                  because a screen that cannot be fed impossible data is
                  worth more than a comment saying it will not be.
                */}
                {row.failed_gate === null ? (
                  <Pill tone="ok">clear</Pill>
                ) : isTelemetry(row.failed_gate) ? (
                  <Pill tone="quiet">{row.failed_gate} · telemetry</Pill>
                ) : (
                  <Pill tone="danger">{row.failed_gate}</Pill>
                )}
              </td>
              <td className="num">{ago(row.created_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
