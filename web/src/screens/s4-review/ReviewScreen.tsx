/**
 * S4 — the draft review. The screen the product is.
 *
 * Ported from `prototype/draft-review.html`, with every number that was
 * hard-coded there now read from `GET /draft/{id}`: the bound spans from
 * `provenance_map`, the checks from `gate_result`, the "only for them" meter
 * from G7's score, the "14 considered, not used" from the stored selection.
 *
 * **Every action is a button you can see.** The line tools sit above the
 * letter and act on the line you last clicked: edit it in your own words, or
 * have it rewritten. The whole letter can be rewritten, copied, or shown with
 * its facts blacked out. Nothing is bound to a letter key, and approving is a
 * click on the button that says what it does — never Enter, which a person
 * presses without meaning to send anything.
 *
 * **What "Edit line" does.** It rewrites the line in your own words, on the
 * server: `PATCH /draft/{id}/sentences/{n}` keeps a citation only where its
 * words survive, re-runs every check, and answers with the draft as it now
 * stands. A line you wrote that cites nothing is marked "your words"; if it
 * claims something about the founder, the Structure check refuses the letter
 * and the line keeps the danger hairline an unsourced claim always has. Undo
 * puts it back — citations included, because the server remembers what an
 * edit dropped.
 *
 * **A refused draft says why, in place of a letter.** The checks that refuse
 * before a word is written leave nothing to read; the sheet shows the reason
 * instead of an empty page and a "0 words" footer.
 *
 * **A guessed address is shown as one, before approval finds out.** ADR-0006
 * lets a letter be drafted to a pattern guess and not sent to one, so the
 * person block names the address and its status, and a guess replaces the
 * approve button's promise with the reason and a way to take the letter
 * elsewhere: Copy takes it, for someone who has confirmed the address
 * themselves and wants to send it from their own mail.
 *
 * **Why approval's 409 is rendered as a prompt and not an error.** §5.0: the
 * mailbox is asked for at the moment it is needed. `POST /approve` refuses
 * with "Nothing to send it with" and three reasons a caller can act on; this
 * screen shows that sentence and a link, because it is the product working,
 * not failing.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Meter, Pill } from '../../components/atoms';
import { Refusal } from '../../components/Refusal';
import { useToast } from '../../components/Toast';
import { ApiError, api } from '../../lib/api/client';
import { GATE_ABOUT, GATE_REFUSAL, TELEMETRY, gateName } from '../../lib/api/gates';
import type { Draft, EditedDraft, EvidenceCandidate, GateResult } from '../../lib/api/schema';
import { loadSerif } from '../../lib/format/fonts';
import { initials, longDate, percent, words } from '../../lib/format';
import { useEscape, useKeymap } from '../../lib/keyboard/useKeymap';
import { cut, survival } from './segments';
import { SentenceEditor } from './SentenceEditor';

/** A draft's state, as a person would say it. */
const STATE_LABEL: Record<string, string> = {
  generating: 'Being written',
  gating: 'Being checked',
  review: 'Ready for review',
  held: 'On hold',
  approved: 'Approved',
  sent: 'Sent',
  rejected: 'Not written',
};

/**
 * A check's verdict in a word. G3 and G4 are telemetry, not gates: §8.10
 * measured them inverted, so they are recorded and never allowed to refuse
 * anything, and drawing a pass or fail beside them would present a number
 * known to point the wrong way as a verdict.
 */
function verdict(gate: GateResult): string {
  if (TELEMETRY.has(gate.gate)) return 'Measured';
  if (gate.outcome === 'pass') return 'Passed';
  if (gate.outcome === 'reject') return 'Failed';
  if (gate.outcome === 'abstain') return 'Skipped';
  return gate.outcome;
}

/** Where a fact came from, and when, without the pipeline's vocabulary. */
const SOURCE_KIND: Record<string, string> = {
  crawl: 'Web page',
  json_api: 'Public directory',
  rss: 'News',
  registry: 'Company registry',
};

function host(url: string | null): string | null {
  if (!url) return null;
  try {
    return new URL(url).host.replace(/^www\./, '');
  } catch {
    return null;
  }
}

function age(days: number | null): string | null {
  if (days === null) return null;
  if (days <= 0) return 'today';
  if (days === 1) return 'yesterday';
  if (days < 60) return `${days} days ago`;
  if (days < 730) return `${Math.round(days / 30)} months ago`;
  return `${Math.round(days / 365)} years ago`;
}

/** Why a considered fact was left out, in words. */
function leftOut(reason: string | null): string {
  if (!reason) return 'Scored lower than the facts used';
  if (reason === 'max_facts') return 'Left out: the letter already had enough facts';
  if (reason === 'max_per_predicate') return 'Left out: another fact of the same kind was used';
  if (reason === 'same_text') return 'Left out: says the same as a fact already used';
  if (reason.startsWith('never_mention:')) return 'Left out: on your never-mention list';
  return `Left out: ${reason.replaceAll('_', ' ')}`;
}

export function ReviewScreen({ draftId }: { draftId: string }): React.ReactNode {
  const say = useToast();
  const client = useQueryClient();
  const [at, setAt] = useState(0);
  const [redacted, setRedacted] = useState(false);
  const [showConsidered, setShowConsidered] = useState(false);
  const [refusal, setRefusal] = useState<ApiError | null>(null);
  const [editing, setEditing] = useState<number | null>(null);
  const lines = useRef<HTMLDivElement | null>(null);

  // §6.4: the serif is this route's cost, not the list's.
  useEffect(loadSerif, []);

  const query = useQuery({ queryKey: ['draft', draftId], queryFn: () => api.draft(draftId) });
  const draft = query.data;

  const approve = useMutation({
    // The idempotency key is the draft id, not a fresh uuid: a retry of this
    // approval must be the same logical action. Appendix C's cross-cutting
    // rule, and §7.10's outbox key is the one that makes it enforceable.
    mutationFn: () => api.approve(draftId, `approve:${draftId}`),
    onSuccess: (result) => {
      setRefusal(null);
      // `⌘Z` withdraws it (docs/23 P1.9), and only while it is still queued:
      // the server refuses once a tick has leased the row, and says so, so
      // the undo never pretends to recall a letter that may have left.
      const outboxId = result.outbox.outbox_id;
      say(`Approved. Queued to send to ${result.outbox.recipient}.`, () =>
        withdraw.mutate(outboxId),
      );
      void client.invalidateQueries({ queryKey: ['draft', draftId] });
      void client.invalidateQueries({ queryKey: ['outbox'] });
    },
    onError: (error) => {
      if (error instanceof ApiError) setRefusal(error);
      else say(error.message);
    },
  });

  const withdraw = useMutation({
    mutationFn: (outboxId: string) => api.withdraw(outboxId),
    onSuccess: () => {
      say('Taken back. Nothing will be sent, and the draft is back in review.');
      void client.invalidateQueries({ queryKey: ['draft', draftId] });
      void client.invalidateQueries({ queryKey: ['outbox'] });
      void client.invalidateQueries({ queryKey: ['queue'] });
    },
    onError: (error: Error) => say(error.message),
  });

  const hold = useMutation({
    mutationFn: (reason: string) => api.hold(draftId, reason, `hold:${draftId}`),
    onSuccess: () => {
      say('On hold. It stays in Review and nothing is sent.');
      void client.invalidateQueries({ queryKey: ['draft', draftId] });
    },
    onError: (error: Error) => say(error.message),
  });

  const copyLetter = useCallback(async () => {
    if (!draft) return;
    const to = draft.recipient.address?.address;
    const text = [
      to ? `To: ${to}` : null,
      draft.subject ? `Subject: ${draft.subject}` : null,
      '',
      draft.body,
    ]
      .filter((line) => line !== null)
      .join('\n');
    try {
      await navigator.clipboard.writeText(text);
      say('Letter copied, with its subject and address.');
    } catch {
      say('This browser would not allow copying. Select the letter and copy it by hand.');
    }
  }, [draft, say]);

  const guessOnly = Boolean(draft?.recipient.address && !draft.recipient.address.sendable);

  const regenerate = useMutation({
    mutationFn: (ordinal: number | undefined) =>
      api.regenerate(
        draftId,
        ordinal === undefined ? {} : { ordinal },
        `regen:${draftId}:${ordinal ?? 'all'}:${draft?.regenerations ?? 0}`,
      ),
    onSuccess: (_, ordinal) => {
      say(
        ordinal === undefined
          ? 'Rewriting the letter from the same facts…'
          : `Rewriting line ${ordinal + 1} from the same facts…`,
      );
      void client.invalidateQueries({ queryKey: ['draft', draftId] });
      void client.invalidateQueries({ queryKey: ['queue'] });
    },
    onError: (error: Error) => say(error.message),
  });

  const editLine = useMutation({
    mutationFn: ({ ordinal, text }: { ordinal: number; text: string; before: string }) =>
      api.editSentence(draftId, ordinal, text),
    onSuccess: (result, sent) => {
      client.setQueryData<Draft>(['draft', draftId], result);
      void client.invalidateQueries({ queryKey: ['queue'] });
      setEditing(null);
      // Undo is the same route with the old text: the server re-anchors the
      // citations the edit dropped, so the line comes back exactly as it was.
      say(
        editMessage(result),
        result.edit.changed
          ? () => editLine.mutate({ ordinal: sent.ordinal, text: sent.before, before: sent.text })
          : undefined,
      );
    },
    onError: (error: Error) => say(error.message),
  });

  useEscape(() => setEditing(null), editing !== null);

  const sentences = draft?.sentences ?? [];
  const cuts = useMemo(() => sentences.map((sentence) => cut(sentence)), [sentences]);
  const dropped = cuts.reduce((sum, c) => sum + c.dropped, 0);
  const { survive, total } = useMemo(() => survival(sentences), [sentences]);

  const move = useCallback(
    (direction: 1 | -1) => {
      setAt((was) => Math.max(0, Math.min(sentences.length - 1, was + direction)));
    },
    [sentences.length],
  );

  const toggleRedaction = useCallback(() => {
    // Announced from the handler, not from inside a `setRedacted` updater:
    // React runs updaters while rendering this screen, so a toast raised there
    // updated `ToastProvider` mid-render (React warns), and Strict Mode's
    // double-run of updaters could announce it twice.
    const now = !redacted;
    setRedacted(now);
    // §6.5, verbatim: "The redaction toggle announces its result:
    // 'Redaction on. 12 of 61 words survive.'"
    say(now ? `Redaction on. ${survive} of ${total} words survive.` : 'Redaction off.');
  }, [redacted, say, survive, total]);

  useKeymap('s4-review', {
    ArrowDown: { label: 'Next line', run: () => move(1), quiet: true },
    ArrowUp: { label: 'Previous line', run: () => move(-1), quiet: true },
  });

  if (query.isError && !query.data) return <Refusal error={query.error} noun="draft" />;
  if (!draft) {
    return (
      <div className="empty">
        <h2>Opening</h2>
      </div>
    );
  }

  const failing = draft.gates.filter((gate) => gate.outcome === 'reject');
  // The line G1 refused as a claim with nothing to cite, if any: an edited
  // line there keeps the danger hairline rather than the "your words" mark.
  const g1 = failing.find((gate) => gate.gate === 'G1');
  const refusedLine = typeof g1?.detail['sentence'] === 'number' ? g1.detail['sentence'] : null;
  const editingLine = editing === null ? undefined : sentences[editing];
  const chosen = draft.evidence.chosen ?? [];
  const considered = draft.evidence.considered ?? [];
  const activeId = `line-${at}`;
  const editable = EDITABLE.includes(draft.state);
  const refused = draft.state === 'rejected' || sentences.length === 0;
  const firstGate = failing[0]?.gate;
  const firstName = draft.recipient.name.split(' ')[0] ?? draft.recipient.name;

  return (
    <div className="work">
      <main className="reader">
        <article className="sheet">
          <div className="sheet-head">
            <span className="to">{draft.recipient.name}</span>
            <span className="sub">{draft.subject ?? (refused ? '' : 'No subject')}</span>
            <span className="sub sub--end">{STATE_LABEL[draft.state] ?? draft.state}</span>
          </div>

          {refused ? (
            <div className="refused" role="status">
              <h2>This letter was not written</h2>
              <p>
                {firstGate
                  ? (GATE_REFUSAL[firstGate] ??
                    `The ${gateName(firstGate)} check refused it.`)
                  : 'The checks refused it.'}
              </p>
              <p className="quiet">
                InReach only writes when it has something true and specific to say to{' '}
                {firstName}.{' '}
                {firstGate === 'G0'
                  ? 'More of your own experience on your résumé gives it more to connect, and new facts about them arrive as they are published.'
                  : 'Writing it again starts from the same facts with fresh wording.'}
              </p>
              <div className="refused-actions">
                {firstGate === 'G0' ? (
                  <Link to="/intake" className="btn btn--primary">
                    Edit your résumé
                  </Link>
                ) : (
                  <button
                    type="button"
                    className="btn btn--primary"
                    disabled={regenerate.isPending}
                    onClick={() => regenerate.mutate(undefined)}
                  >
                    Write it again
                  </button>
                )}
                <Link
                  to="/person/$personId"
                  params={{ personId: draft.recipient.person_id }}
                  className="btn btn--secondary"
                >
                  Back to {firstName}
                </Link>
              </div>
            </div>
          ) : (
            <>
              <div className="sheet-tools" role="toolbar" aria-label="Letter tools">
                <span className="sheet-tools-at">Line {at + 1}</span>
                <button
                  type="button"
                  className="btn btn--ghost"
                  disabled={!editable || editLine.isPending}
                  onClick={() => setEditing(at)}
                >
                  Edit line
                </button>
                <button
                  type="button"
                  className="btn btn--ghost"
                  disabled={!editable || regenerate.isPending}
                  onClick={() => regenerate.mutate(at)}
                >
                  Rewrite line
                </button>
                <span className="grow" />
                <button
                  type="button"
                  className="btn btn--ghost"
                  disabled={!editable || regenerate.isPending}
                  onClick={() => regenerate.mutate(undefined)}
                >
                  Rewrite letter
                </button>
                <button
                  type="button"
                  className="btn btn--ghost"
                  aria-pressed={redacted}
                  title="Black out every cited fact, to see how much of the letter is only for them"
                  onClick={toggleRedaction}
                >
                  {redacted ? 'Show the facts' : 'Hide the facts'}
                </button>
                <button type="button" className="btn btn--ghost" onClick={() => void copyLetter()}>
                  Copy
                </button>
              </div>

              {/* §6.5: "The letter is a list of <p> elements in a labelled region"
                  and "the active line is announced via aria-activedescendant on
                  the list container". */}
              <div
                className="lines"
                ref={lines}
                role="listbox"
                tabIndex={0}
                aria-label={`The letter to ${draft.recipient.name}`}
                aria-activedescendant={activeId}
              >
                {sentences.map((sentence, index) => {
                  const pieces = cuts[index]?.pieces ?? [];
                  const own =
                    sentence.edited && sentence.bindings.length === 0 && refusedLine !== index;
                  const unbound = !own && pieces.every((piece) => !piece.bound);
                  return (
                    <div
                      className="line"
                      role="option"
                      id={`line-${index}`}
                      key={sentence.ordinal}
                      aria-selected={index === at}
                      data-on={index === at ? '1' : '0'}
                      data-editing={editing === index ? '1' : '0'}
                      onClick={() => setAt(index)}
                      onDoubleClick={() => {
                        if (editable) setEditing(index);
                      }}
                    >
                      <div className="num" aria-hidden="true">
                        {index + 1}
                      </div>
                      <p>
                        {pieces.map((piece, pieceAt) => {
                          if (!piece.bound) {
                            return unbound ? (
                              <span className="unbound" key={pieceAt}>
                                {piece.text}
                              </span>
                            ) : (
                              <span key={pieceAt}>{piece.text}</span>
                            );
                          }
                          return (
                            <span
                              className={
                                piece.retracted
                                  ? `unbound${redacted ? ' redacted' : ''}`
                                  : `bound${redacted ? ' redacted' : ''}`
                              }
                              key={pieceAt}
                            >
                              {piece.text}
                            </span>
                          );
                        })}
                        {sentence.edited ? (
                          <span className="own-tag">{own ? 'your words' : 'edited'}</span>
                        ) : null}
                      </p>
                    </div>
                  );
                })}
              </div>

              {editingLine ? (
                <SentenceEditor
                  key={editingLine.ordinal}
                  sentence={editingLine}
                  line={(editing ?? 0) + 1}
                  saving={editLine.isPending}
                  onSave={(text) =>
                    editLine.mutate({ ordinal: editingLine.ordinal, text, before: editingLine.text })
                  }
                  onCancel={() => setEditing(null)}
                />
              ) : null}

              <div className="sheet-foot">
                <span>
                  <b>{words(draft.body)}</b> words
                </span>
                <span>
                  <b>{chosen.length}</b> of {chosen.length + considered.length} facts used
                </span>
                <span>
                  <b>{new Set(chosen.map((c) => c.source)).size}</b> sources
                </span>
                {draft.regenerations > 0 ? (
                  <span>
                    rewritten <b>{draft.regenerations}</b>×
                  </span>
                ) : null}
                {dropped > 0 ? (
                  <span>
                    <Pill tone="danger" live>
                      {dropped} citation{dropped === 1 ? '' : 's'} no longer match the text
                    </Pill>
                  </span>
                ) : null}
              </div>
            </>
          )}
        </article>
      </main>

      <aside className="inspector" aria-label="Evidence and checks">
        <div className="inspector-body">
          <section className="block">
            <div className="person">
              <div className="avatar" aria-hidden="true">
                {initials(draft.recipient.name)}
              </div>
              <div>
                <div className="nm">
                  <Link to="/person/$personId" params={{ personId: draft.recipient.person_id }}>
                    {draft.recipient.name}
                  </Link>
                </div>
                <div className="rl">
                  {[draft.recipient.role, draft.recipient.company].filter(Boolean).join(' · ')}
                </div>
              </div>
            </div>
            <div className="check check--pad">
              <span className="k mono">
                {draft.recipient.address?.address ?? 'No address found'}
              </span>
              <span className="v">
                {draft.recipient.address ? (
                  <Pill tone={draft.recipient.address.sendable ? 'ok' : 'warn'}>
                    {ADDRESS_STATUS[draft.recipient.address.status] ??
                      draft.recipient.address.status}
                  </Pill>
                ) : null}
              </span>
            </div>
            {guessOnly && !refused ? (
              <p className="check">
                <span className="k">
                  This address is a guess from the company’s pattern, and nothing has confirmed
                  it. InReach only sends to confirmed addresses, because a bounce hurts every
                  later letter. Copy the letter to send it yourself once you know the address.
                </span>
              </p>
            ) : null}
          </section>

          <section className="block">
            <div className="block-head">
              <h3>{refused ? 'Facts it had to work with' : 'Facts it cites'}</h3>
              <span className="n">
                {chosen.length} of {chosen.length + considered.length}
              </span>
            </div>
            <ul className="evlist">
              {chosen.map((candidate) => (
                <EvidenceRow
                  key={candidate.fact_id}
                  candidate={candidate}
                  ordinal={ordinalFor(draft, candidate.fact_id)}
                  selected={ordinalFor(draft, candidate.fact_id) === at}
                  onSelect={(ordinal) => {
                    if (ordinal !== undefined) setAt(ordinal);
                  }}
                />
              ))}
            </ul>
            {considered.length > 0 ? (
              <button
                type="button"
                className="btn btn--ghost btn--block"
                aria-expanded={showConsidered}
                onClick={() => setShowConsidered((was) => !was)}
              >
                {showConsidered ? 'Hide' : 'Show'} {considered.length} more considered, not used
              </button>
            ) : null}
            {showConsidered ? (
              <ul className="evlist">
                {considered.map((candidate) => (
                  <li key={candidate.fact_id}>
                    <div className="ev">
                      <div className="ix">·</div>
                      <div>
                        <div className="fact">{candidate.text ?? candidate.predicate}</div>
                        <div className="src">{leftOut(candidate.dropped_for)}</div>
                      </div>
                    </div>
                  </li>
                ))}
              </ul>
            ) : null}
          </section>

          <section className="block">
            <div className="block-head">
              <h3>Checks</h3>
              {failing.length > 0 ? (
                <Pill tone="danger" live>
                  {failing.length} failed
                </Pill>
              ) : (
                <Pill tone="ok" live>
                  All passed
                </Pill>
              )}
            </div>
            {draft.gates.map((gate) => (
              <div
                className={
                  TELEMETRY.has(gate.gate)
                    ? 'check'
                    : gate.outcome === 'reject'
                      ? 'check check--bad'
                      : gate.outcome === 'pass'
                        ? 'check check--ok'
                        : 'check'
                }
                key={gate.gate}
                title={GATE_ABOUT[gate.gate]}
              >
                <span className="k">{gateName(gate.gate)}</span>
                <span className="v">{verdict(gate)}</span>
              </div>
            ))}
            {draft.retracted_citations > 0 ? (
              // Not the same thing as Currency above. That is the verdict
              // recorded when the draft was checked; this is the ledger re-read
              // now, and a draft can sit in review for a day. `POST /approve`
              // re-reads it too and refuses — the screen says so first.
              <div className="check check--bad">
                <span className="k">Facts withdrawn since it was checked</span>
                <span className="v">{draft.retracted_citations}</span>
              </div>
            ) : null}
          </section>

          {refused ? null : (
            <section className="block">
              <div className="block-head">
                <h3>Only for them</h3>
                <span className="n">{percent(draft.only_for_them)}</span>
              </div>
              <Meter value={draft.only_for_them} label="How much of the letter fits only them" />
              <p className="check check--pad">
                <span className="k">
                  {redacted
                    ? `With the facts hidden, ${survive} of ${total} words are left.`
                    : 'How much of the letter would not fit anyone else.'}
                </span>
              </p>
            </section>
          )}

          {refusal ? (
            <section className="block">
              <div className="block-head">
                <h3>{refusal.title}</h3>
              </div>
              {/* §5.0: this is the product asking for the mailbox at the moment
                  it is needed. The backend wrote the sentence; it is shown. */}
              <p className="check">
                <span className="k">{refusal.detail}</span>
              </p>
              {refusal.status === 409 ? (
                <Link to="/connect" className="btn btn--secondary btn--block">
                  Connect a mailbox
                </Link>
              ) : null}
            </section>
          ) : null}
        </div>

        {refused ? null : (
          <div className="actions">
            {draft.state === 'review' ? (
              <button
                type="button"
                className="btn btn--secondary btn--lg"
                disabled={hold.isPending}
                onClick={() =>
                  hold.mutate(
                    failing.length > 0
                      ? `${failing.map((g) => gateName(g.gate)).join(', ')} failed`
                      : 'held from review',
                  )
                }
              >
                Hold
              </button>
            ) : null}
            {guessOnly ? (
              <button
                type="button"
                className="btn btn--primary btn--lg"
                onClick={() => void copyLetter()}
              >
                Copy letter
              </button>
            ) : (
              <button
                type="button"
                className="btn btn--primary btn--lg"
                disabled={approve.isPending || draft.state !== 'review'}
                onClick={() => approve.mutate()}
              >
                {draft.state === 'review'
                  ? approve.isPending
                    ? 'Approving…'
                    : 'Approve & send'
                  : (STATE_LABEL[draft.state] ?? draft.state)}
              </button>
            )}
          </div>
        )}
      </aside>
    </div>
  );
}

/** How sure the address is, as a person would say it. */
const ADDRESS_STATUS: Record<string, string> = {
  confirmed: 'Confirmed',
  inferred: 'Likely',
  guessed: 'Guessed',
};

/** The states `PATCH /draft/{id}/sentences/{n}` accepts (`revise.EDITABLE`). */
const EDITABLE = ['review', 'held'];

/** What the server did with an edit, in one toast. */
function editMessage(result: EditedDraft): string {
  const edit = result.edit;
  if (!edit.changed) return 'No change';
  if (!edit.passed) {
    const gate = result.gates.find((g) => g.gate === edit.failed_gate);
    const why = typeof gate?.detail['why'] === 'string' ? gate.detail['why'] : 'see the checks';
    const name = edit.failed_gate ? `The ${gateName(edit.failed_gate)} check` : 'A check';
    return `Saved, but ${name} now refuses the letter: ${why}`;
  }
  const n = (count: number) => (count === 1 ? 'one citation' : `${count} citations`);
  if (edit.dropped.length > 0) return `Saved. ${sentenceCase(n(edit.dropped.length))} dropped, because their words are gone.`;
  if (edit.kept.length > 0) return `Saved. ${sentenceCase(n(edit.kept.length))} kept.`;
  return 'Saved in your own words, with nothing to cite.';
}

function sentenceCase(text: string): string {
  return text ? text[0]!.toUpperCase() + text.slice(1) : text;
}

/** Which sentence cites this fact. Read from the provenance map, not guessed. */
function ordinalFor(draft: Draft, factId: string): number | undefined {
  for (const [ordinal, bindings] of Object.entries(draft.provenance_map)) {
    if (bindings.some((binding) => binding.fact_id === factId)) return Number(ordinal);
  }
  return undefined;
}

function EvidenceRow({
  candidate,
  ordinal,
  selected,
  onSelect,
}: {
  candidate: EvidenceCandidate;
  ordinal: number | undefined;
  selected: boolean;
  onSelect: (ordinal: number | undefined) => void;
}): React.ReactNode {
  const source = [
    host(candidate.source) ?? SOURCE_KIND[candidate.source_kind ?? ''] ?? candidate.source_kind,
    candidate.observed ? longDate(candidate.observed) : null,
    age(candidate.age_days),
  ]
    .filter(Boolean)
    .join(' · ');
  return (
    // §6.5: "Evidence rows are <button>s inside a <ul>, labelled with the fact
    // text and the sentence they support."
    <li>
      <button
        type="button"
        className="ev"
        data-on={selected ? '1' : '0'}
        aria-label={
          ordinal === undefined
            ? `${candidate.text ?? candidate.predicate}, not cited by any sentence`
            : `${candidate.text ?? candidate.predicate}, supports sentence ${ordinal + 1}`
        }
        onClick={() => onSelect(ordinal)}
      >
        <div className="ix" aria-hidden="true">
          {ordinal === undefined ? '·' : ordinal + 1}
        </div>
        <div>
          <div className="fact">{candidate.text ?? candidate.predicate}</div>
          <div className="src">{source}</div>
          <Meter value={candidate.relevance} label="How relevant to you" />
        </div>
      </button>
    </li>
  );
}
