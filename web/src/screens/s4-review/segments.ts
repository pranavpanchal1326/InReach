/**
 * A sentence, cut into bound and unbound pieces.
 *
 * docs/06's UI contract item 1 is that every claim shows what it is bound to,
 * and §5.4 draws that as a hairline under the bound span — "a bound span is
 * marked by a hairline, not by a colour of its own". That needs the sentence
 * split at the binding offsets, which is this module.
 *
 * **Overlaps are merged, not nested.** `draft_binding` has one row per
 * (ordinal, fact_id) with a span, and two facts can be cited by overlapping
 * phrases. Nesting the spans would mean a `<span>` inside a `<span>` with two
 * hairlines stacked under four words; merging means one hairline over the
 * union and both facts attached to it, which is what the evidence rail is
 * for. The merged piece therefore carries `factIds`, plural.
 *
 * **An out-of-range span is dropped, loudly.** The offsets come from the
 * generator and the text from the same row, so a span past the end of the
 * sentence means the two disagree — a regeneration that rewrote the text
 * without rewriting the bindings. Dropping it silently would paint a hairline
 * under the wrong words, which is the one failure §5.4 cannot have: it would
 * attribute a claim to a source that does not support it. So it is dropped
 * and counted, and S4 renders the count as a warning.
 */

import type { Binding, Sentence } from '../../lib/api/schema';

export interface Piece {
  text: string;
  bound: boolean;
  factIds: string[];
  retracted: boolean;
}

export interface Cut {
  pieces: Piece[];
  /** Spans that did not fit the text. Non-zero means the draft is inconsistent. */
  dropped: number;
}

function usable(binding: Binding, length: number): boolean {
  const [start, end] = binding.span;
  return (
    Number.isInteger(start) &&
    Number.isInteger(end) &&
    start >= 0 &&
    end <= length &&
    end > start
  );
}

export function cut(sentence: Sentence): Cut {
  const text = sentence.text;
  const good = sentence.bindings.filter((b) => usable(b, text.length));
  const dropped = sentence.bindings.length - good.length;
  if (good.length === 0) {
    return { pieces: [{ text, bound: false, factIds: [], retracted: false }], dropped };
  }

  const sorted = [...good].sort((a, b) => a.span[0] - b.span[0] || a.span[1] - b.span[1]);
  const merged: { start: number; end: number; factIds: string[]; retracted: boolean }[] = [];
  for (const binding of sorted) {
    const [start, end] = binding.span;
    const last = merged.at(-1);
    if (last && start <= last.end) {
      last.end = Math.max(last.end, end);
      last.factIds.push(binding.fact_id);
      last.retracted = last.retracted || binding.retracted;
      continue;
    }
    merged.push({ start, end, factIds: [binding.fact_id], retracted: binding.retracted });
  }

  const pieces: Piece[] = [];
  let at = 0;
  for (const span of merged) {
    if (span.start > at) {
      pieces.push({ text: text.slice(at, span.start), bound: false, factIds: [], retracted: false });
    }
    pieces.push({
      text: text.slice(span.start, span.end),
      bound: true,
      factIds: span.factIds,
      retracted: span.retracted,
    });
    at = span.end;
  }
  if (at < text.length) {
    pieces.push({ text: text.slice(at), bound: false, factIds: [], retracted: false });
  }
  return { pieces, dropped };
}

const WORD = /\S+/g;

/**
 * §7.9's swap test, drawn: what is left when the bound spans are blacked out.
 *
 * Counts words, not characters, because the number is read aloud in §6.5's
 * announcement ("12 of 61 words survive") and because a character count
 * rewards long words. A piece's words are attributed to the piece they start
 * in, which is the only ambiguity: a binding that cuts a word in half is a
 * generator bug the `dropped` count above does not catch, and splitting it
 * would under-count the survivors — the safe direction, since the claim this
 * number supports is "little survives".
 */
export function survival(sentences: readonly Sentence[]): { survive: number; total: number } {
  let survive = 0;
  let total = 0;
  for (const sentence of sentences) {
    for (const piece of cut(sentence).pieces) {
      const words = piece.text.match(WORD)?.length ?? 0;
      total += words;
      if (!piece.bound) survive += words;
    }
  }
  return { survive, total };
}
