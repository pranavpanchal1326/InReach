/**
 * The review queue: the drafts, not the candidates.
 *
 * S2 answers "who is worth a letter"; this answers "what happened to the
 * letters". It reads every state, not only `review`, because the first thing
 * a person does after asking for a draft is look for it here — and a draft the
 * checks refused used to vanish from this screen without a word. Now it is
 * listed under "Not written" with the reason in a sentence, and the one being
 * written is listed as being written.
 *
 * Approved and sent letters are left to the Sent screen, which owns them.
 */

import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { Refusal } from '../../components/Refusal';
import { api } from '../../lib/api/client';
import { GATE_REFUSAL, gateName, isTelemetry } from '../../lib/api/gates';
import type { QueueRow } from '../../lib/api/schema';
import { ago } from '../../lib/format';

const GROUPS: { key: string; title: string; states: readonly string[] }[] = [
  { key: 'review', title: 'Ready for you', states: ['review'] },
  { key: 'writing', title: 'Being written', states: ['generating', 'gating'] },
  { key: 'held', title: 'On hold', states: ['held'] },
  { key: 'refused', title: 'Not written', states: ['rejected'] },
];

/**
 * A refusal in one sentence. A telemetry gate can never be the reason (§8.10
 * measured G3 and G4 inverted, so both always abstain); if one is named
 * anyway it is not trusted as a verdict.
 */
function refusal(row: QueueRow): string {
  const gate = row.failed_gate;
  if (gate === null || isTelemetry(gate)) return 'The checks refused this letter.';
  return GATE_REFUSAL[gate] ?? `The ${gateName(gate)} check refused this letter.`;
}

export function QueueScreen(): React.ReactNode {
  // The shell's own key and fetch, so this screen and the sidebar count are
  // one request and one cache, polled while anything is being written.
  const query = useQuery({ queryKey: ['queue', null], queryFn: () => api.queue() });

  if (query.isError && !query.data) return <Refusal error={query.error} noun="queue" />;
  if (!query.data) {
    return (
      <div className="empty">
        <h2>Opening the queue</h2>
      </div>
    );
  }

  const { drafts, counts } = query.data;
  const groups = GROUPS.map((group) => ({
    ...group,
    rows: drafts.filter((row) => group.states.includes(row.state)),
  })).filter((group) => group.rows.length > 0);
  const ready = groups.some((group) => group.key === 'review');

  if (groups.length === 0) {
    return (
      <div className="empty">
        <h2>Nothing to review</h2>
        <p>
          {(counts['sent'] ?? 0) + (counts['approved'] ?? 0) > 0
            ? 'Every letter you approved is on the Sent page.'
            : 'Open someone on the People page and ask for a draft. It appears here when it is ready.'}
        </p>
        <Link to="/" className="btn btn--secondary">
          Find someone to write to
        </Link>
      </div>
    );
  }

  return (
    <div className="outbox queue">
      {ready ? null : (
        <p className="queue-lead">
          Nothing is waiting for your review. Here is what happened to the letters you asked for.
        </p>
      )}
      {groups.map((group) => (
        <section key={group.key} className="queue-group" aria-labelledby={`q-${group.key}`}>
          <h2 id={`q-${group.key}`} className="outbox-h">
            {group.title}
            {/* Without it the heading's name runs together: "Not written1". */}
            <span className="visually-hidden">, </span>
            <span className="n">{group.rows.length}</span>
          </h2>
          <ul className="qlist">
            {group.rows.map((row) => (
              <li key={row.draft_id}>
                <QueueItem row={row} group={group.key} />
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}

function QueueItem({ row, group }: { row: QueueRow; group: string }): React.ReactNode {
  const who = (
    <span className="qrow-who">
      <b>{row.recipient}</b>
      {row.company ? <span>{row.company}</span> : null}
    </span>
  );

  if (group === 'writing') {
    return (
      <div className="qrow" data-group={group}>
        {who}
        <span className="qrow-what">
          <span className="spin" aria-hidden="true" /> Writing from the facts on file…
        </span>
        <span className="qrow-when">{ago(row.created_at)}</span>
      </div>
    );
  }

  return (
    <Link
      to="/draft/$draftId"
      params={{ draftId: row.draft_id }}
      className="qrow"
      data-group={group}
    >
      {who}
      <span className="qrow-what">
        {group === 'refused' ? (
          refusal(row)
        ) : (
          <>
            {row.subject ?? 'No subject'}
            <span className="qrow-meta">
              {row.bindings} fact{row.bindings === 1 ? '' : 's'} cited
            </span>
          </>
        )}
      </span>
      <span className="qrow-when">
        {group === 'refused' ? 'See the checks' : ago(row.created_at)}
      </span>
    </Link>
  );
}
