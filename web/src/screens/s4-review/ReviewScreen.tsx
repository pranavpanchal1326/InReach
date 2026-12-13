/**
 * S4 — the draft review. The screen the product is.
 *
 * Ported from `prototype/draft-review.html`, with every number that was
 * hard-coded there now read from `GET /draft/{id}`: the bound spans from
 * `provenance_map`, the checks from `gate_result`, the "only for them" meter
 * from G7's score, the "14 considered, not used" from the stored selection.
 *
 * **What `x` does, and does not.** The prototype's `x` struck a line through
 * and said "cut". There is no route that removes a sentence from a draft —
 * Appendix C has `regenerate` with an `ordinal` and nothing else — so `x`
 * marks the line locally and `r` is what acts on the mark: regenerating a
 * marked line sends its ordinal, which is exactly the targeted feedback
 * `RegenerateRequest.ordinal` exists for. A cut that pretended to edit the
 * stored draft would be a lie about where the text comes from.
 *
 * **What `e` does.** It rewrites the active line in your own words, on the
 * server: `PATCH /draft/{id}/sentences/{n}` keeps a citation only where its
 * words survive, re-runs every check, and answers with the draft as it now
 * stands. A line you wrote that cites nothing is marked "your words"; if it
 * claims something about the founder, G1 refuses the letter and the line keeps
 * the danger hairline an unsourced claim always has. `⌘Z` puts it back —
 * citations included, because the server remembers what an edit dropped.
 *
 * **A guessed address is shown as one, before approval finds out.** ADR-0006
 * lets a letter be drafted to a pattern guess and not sent to one, so the
 * person block names the address and its status, and a guess replaces the
 * approve button's promise with the reason and a way to take the letter
 * elsewhere: `c` copies it, for someone who has confirmed the address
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
import { TELEMETRY } from '../../lib/api/gates';
import type { Draft, EditedDraft, EvidenceCandidate, GateResult } from '../../lib/api/schema';
import { loadSerif } from '../../lib/format/fonts';
import { initials, percent, score, words } from '../../lib/format';
import { useEscape, useKeymap } from '../../lib/keyboard/useKeymap';
import { cut, survival } from './segments';
import { SentenceEditor } from './SentenceEditor';

/**
 * The gates, named as `margin/generate/gates.py` names them.
 *
 * Taken from `GATE_ORDER` and that module's own table, not from the
 * prototype's labels — the prototype wrote "Phrase & burstiness" as one row
 * and "Specificity" as a gate, and both are wrong in a way that matters:
 * **G3 and G4 are telemetry, not gates.** §8.10 measured their AUC at 0.393
 * and 0.319 — inverted, worse than a coin — so they are computed, recorded,
 * and never allowed to refuse anything. A screen that drew them beside G6
 * with a pass or a fail would be presenting a number known to point the wrong
 * way as a verdict. `tests/s4-review.test.tsx` is what caught the first
 * version of this map having four of the eight labels on the wrong gate.
 */
const GATE_LABEL: Record<string, string> = {
  G1: 'Structural',
  G2: 'Phrase blocklist',
  G3: 'Burstiness',
  G4: 'Specificity',
  G5: 'Fact currency',
  G6: 'NLI entailment',
  G7: 'Swap test',
  G8: 'Perplexity',
};

function gateValue(gate: GateResult): string {
  if (gate.outcome === 'pass' && gate.score === null) return 'pass';
  if (gate.score === null) return gate.outcome;
  return gate.score.toFixed(2);
}

export function ReviewScreen({ draftId }: { draftId: string }): React.ReactNode {
  const say = useToast();
  const client = useQueryClient();
  const [at, setAt] = useState(0);
  const [cutLines, setCutLines] = useState<ReadonlySet<number>>(new Set<number>());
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
      say(`Queued for ${result.outbox.recipient} · nothing sends until a tick claims it`, () =>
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
      say('Withdrawn. Nothing will send; the draft is back in review.');
      void client.invalidateQueries({ queryKey: ['draft', draftId] });
      void client.invalidateQueries({ queryKey: ['outbox'] });
      void client.invalidateQueries({ queryKey: ['queue'] });
    },
    onError: (error: Error) => say(error.message),
  });

  const hold = useMutation({
    mutationFn: (reason: string) => api.hold(draftId, reason, `hold:${draftId}`),
    onSuccess: () => {
      say('Held. It stays in the queue and sends nothing.');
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
      say('Letter copied, with its subject and address');
    } catch {
      say('This browser would not allow copying — select the letter and copy it by hand');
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
    onSuccess: () => {
      say('Regenerating from the same facts');
      void client.invalidateQueries({ queryKey: ['draft', draftId] });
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

  const flip = useCallback((line: number) => {
    setCutLines((was) => {
      const next = new Set(was);
      if (next.has(line)) next.delete(line);
      else next.add(line);
      return next;
    });
  }, []);

  const toggleCut = useCallback(() => {
    // Decided from the current set, outside the updater: React may run an
    // updater twice, and a toast is not something to say twice.
    const marking = !cutLines.has(at);
    flip(at);
    say(
      marking ? `Line ${at + 1} marked · r rewrites it` : `Line ${at + 1} restored`,
      () => flip(at),
    );
  }, [at, cutLines, flip, say]);

  const toggleRedaction = useCallback(() => {
    setRedacted((was) => {
      const now = !was;
      // §6.5, verbatim: "The redaction toggle announces its result:
      // 'Redaction on. 12 of 61 words survive.'"
      say(now ? `Redaction on. ${survive} of ${total} words survive.` : 'Redaction off.');
      return now;
    });
  }, [say, survive, total]);

  useKeymap('s4-review', {
    j: { label: 'Next line', run: () => move(1) },
    k: { label: 'Previous line', run: () => move(-1) },
    ArrowDown: { label: 'Next line', run: () => move(1), quiet: true },
    ArrowUp: { label: 'Previous line', run: () => move(-1), quiet: true },
    x: { label: 'Mark line', run: toggleCut },
    r: {
      label: 'Regenerate',
      run: () => regenerate.mutate(cutLines.has(at) ? at : undefined),
    },
    e: {
      label: 'Edit line',
      run: () => {
        if (!draft) return;
        if (!EDITABLE.includes(draft.state)) {
          say(`A draft that is ${draft.state} cannot be edited — what was approved is what sends`);
          return;
        }
        setEditing(at);
      },
    },
    c: { label: 'Copy letter', run: () => void copyLetter() },
    Enter: {
      label: 'Approve & send',
      run: () =>
        guessOnly
          ? say('This address is a guess — InReach will not send to it. c copies the letter.')
          : approve.mutate(),
    },
    'Alt+r': { label: 'Redaction test', run: toggleRedaction },
  });

  if (query.isError) return <Refusal error={query.error} noun="draft" />;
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

  return (
    <div className="work">
      <main className="reader">
        <article className="sheet">
          <div className="sheet-head">
            <span className="to">{draft.recipient.name}</span>
            <span className="sub">{draft.subject ?? 'no subject — refused'}</span>
            <span className="sub mono sub--end">{draft.state}</span>
          </div>

          {/* §6.5: "The letter is a list of <p> elements in a labelled region"
              and "the active line is announced via aria-activedescendant on
              the list container, so a screen reader follows j/k". */}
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
                  data-cut={cutLines.has(index) ? '1' : '0'}
                  data-editing={editing === index ? '1' : '0'}
                  onClick={() => setAt(index)}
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
                          title={piece.factIds.join(', ')}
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
            <span>
              <b>{draft.regenerations}</b> regenerations
            </span>
            {dropped > 0 ? (
              <span>
                <Pill tone="danger" live>
                  {dropped} binding{dropped === 1 ? '' : 's'} do not fit the text
                </Pill>
              </span>
            ) : null}
          </div>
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
                    {draft.recipient.address.status}
                  </Pill>
                ) : null}
              </span>
            </div>
            {guessOnly ? (
              <p className="check">
                <span className="k">
                  A pattern guess that nothing has confirmed. InReach sends only to confirmed or
                  inferred addresses, because a wrong guess bounces and costs your sender
                  reputation for every later letter.
                </span>
              </p>
            ) : null}
          </section>

          <section className="block">
            <div className="block-head">
              <h3>Evidence</h3>
              <span className="n mono">
                {chosen.length} / {chosen.length + considered.length}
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
                {considered.length} considered, not used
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
                        <div className="src">
                          {candidate.dropped_for
                            ? `dropped: ${candidate.dropped_for}`
                            : `scored ${candidate.score.toFixed(3)}`}
                          {candidate.reason ? ` · ${candidate.reason}` : ''}
                        </div>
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
                  {failing.length} failing
                </Pill>
              ) : (
                <Pill tone="ok" live>
                  all pass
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
              >
                <span className="k">
                  {GATE_LABEL[gate.gate] ?? gate.gate}
                  {TELEMETRY.has(gate.gate) ? ' · telemetry' : ''}
                </span>
                <span className="v">{gateValue(gate)}</span>
              </div>
            ))}
            {draft.retracted_citations > 0 ? (
              // Not the same thing as G5 above. G5 is the verdict the gate
              // recorded when the draft was gated; this is the ledger re-read
              // now, and a draft can sit in review for a day. `POST /approve`
              // re-reads it too and refuses — the screen says so first.
              <div className="check check--bad">
                <span className="k">Retracted since gating</span>
                <span className="v">{draft.retracted_citations}</span>
              </div>
            ) : null}
          </section>

          <section className="block">
            <div className="block-head">
              <h3>Only for them</h3>
              <span className="n mono">{percent(draft.only_for_them)}</span>
            </div>
            <Meter value={draft.only_for_them} label="Swap-test score" />
            <div className="check check--pad">
              <span className="k">
                {redacted
                  ? `${survive} of ${total} words survive redaction`
                  : 'Words that survive redaction'}
              </span>
              <span className="v">{score(draft.only_for_them)}</span>
            </div>
          </section>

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
            </section>
          ) : null}
        </div>

        <div className="actions">
          <button
            type="button"
            className="btn btn--secondary btn--lg"
            disabled={hold.isPending}
            onClick={() =>
              hold.mutate(
                failing.length > 0
                  ? `${failing.map((g) => g.gate).join(', ')} failing`
                  : 'held from review',
              )
            }
          >
            Hold
          </button>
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
              {draft.state === 'review' ? 'Approve & send' : draft.state}
            </button>
          )}
        </div>
      </aside>
    </div>
  );
}

/** The states `PATCH /draft/{id}/sentences/{n}` accepts (`revise.EDITABLE`). */
const EDITABLE = ['review', 'held'];

/** What the server did with an edit, in one toast. */
function editMessage(result: EditedDraft): string {
  const edit = result.edit;
  if (!edit.changed) return 'No change';
  if (!edit.passed) {
    const gate = result.gates.find((g) => g.gate === edit.failed_gate);
    const why = typeof gate?.detail['why'] === 'string' ? gate.detail['why'] : 'see the checks';
    const name = edit.failed_gate ? (GATE_LABEL[edit.failed_gate] ?? edit.failed_gate) : 'A check';
    return `Saved, but ${name} now refuses the letter: ${why}`;
  }
  const n = (count: number) => (count === 1 ? 'citation' : `${count} citations`);
  if (edit.dropped.length > 0) return `Saved · ${n(edit.dropped.length)} dropped — their words are gone`;
  if (edit.kept.length > 0) return `Saved · ${n(edit.kept.length)} kept`;
  return 'Saved · your own words, nothing to cite';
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
    candidate.source_kind,
    candidate.observed?.slice(0, 10),
    candidate.age_days === null ? null : `${candidate.age_days}d old`,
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
          <Meter value={candidate.relevance} label="relevance" />
        </div>
      </button>
    </li>
  );
}
