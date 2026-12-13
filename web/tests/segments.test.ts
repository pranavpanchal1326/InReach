/**
 * `cut` and `survival` — the two functions a wrong hairline would come from.
 *
 * The one that matters is the out-of-range span. A binding whose offsets no
 * longer fit the sentence means the text was rewritten and the provenance was
 * not; painting the hairline anyway would attribute a claim to a source that
 * does not support it, which is the single failure §5.4 cannot have.
 */

import { describe, expect, it } from 'vitest';
import { cut, survival } from '../src/screens/s4-review/segments';
import type { Binding, Sentence } from '../src/lib/api/schema';

function binding(span: [number, number], over: Partial<Binding> = {}): Binding {
  return {
    fact_id: `f-${span[0]}-${span[1]}`,
    span,
    predicate: 'p',
    object_text: 'o',
    source_url: null,
    source_kind: 'repo',
    observed: null,
    fetched_at: null,
    confidence: 0.5,
    retracted: false,
    valid_to: null,
    ...over,
  };
}

function sentence(text: string, bindings: Binding[] = []): Sentence {
  return { ordinal: 0, text, bindings, edited: false };
}

describe('cut', () => {
  it('splits a sentence at the binding, keeping every character', () => {
    const { pieces } = cut(sentence('Hi there friend', [binding([3, 8])]));
    expect(pieces.map((p) => p.text).join('')).toBe('Hi there friend');
    expect(pieces.map((p) => p.bound)).toEqual([false, true, false]);
    expect(pieces[1]?.text).toBe('there');
  });

  it('merges overlapping spans into one piece carrying both facts', () => {
    const { pieces } = cut(
      sentence('alpha beta gamma', [binding([0, 10]), binding([6, 16])]),
    );
    const bound = pieces.filter((p) => p.bound);
    expect(bound).toHaveLength(1);
    expect(bound[0]?.text).toBe('alpha beta gamma');
    expect(bound[0]?.factIds).toHaveLength(2);
  });

  it('marks the merged piece retracted when any of its facts is', () => {
    const { pieces } = cut(
      sentence('alpha beta', [binding([0, 5]), binding([3, 10], { retracted: true })]),
    );
    expect(pieces.filter((p) => p.bound)[0]?.retracted).toBe(true);
  });

  it('drops a span past the end of the text and says how many', () => {
    const { pieces, dropped } = cut(sentence('short', [binding([2, 400])]));
    expect(dropped).toBe(1);
    expect(pieces).toEqual([{ text: 'short', bound: false, factIds: [], retracted: false }]);
  });

  it('drops an inverted or empty span', () => {
    expect(cut(sentence('short', [binding([3, 3])])).dropped).toBe(1);
    expect(cut(sentence('short', [binding([4, 2])])).dropped).toBe(1);
  });
});

describe('survival', () => {
  it('counts the words the swap test leaves standing', () => {
    const sentences = [
      sentence('Hi Aditi saw you moved billing to Razorpay', [binding([17, 42])]),
      sentence('Worth fifteen minutes this week?'),
    ];
    const { survive, total } = survival(sentences);
    // The bound span covers four of the first sentence's eight words, so
    // four survive there and all five of the second sentence's do.
    expect(survive).toBe(9);
    expect(total).toBe(13);
  });

  it('is 100% when nothing is bound, which is the failing swap test', () => {
    const { survive, total } = survival([sentence('I would love to connect with you')]);
    expect(survive).toBe(total);
  });
});
