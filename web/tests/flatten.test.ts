/** S2's item stream: tiers in order, the declined tier present when folded. */

import { describe, expect, it } from 'vitest';
import { flatten, reasonLine, selectable, tierJump } from '../src/screens/s2-list/flatten';
import { LIST } from '../src/stories/fixtures';
import type { ListRow } from '../src/lib/api/schema';

const counts = { strong: 2, worth: 1, thin: 23 };

describe('flatten', () => {
  it('puts a header before each tier, strongest first', () => {
    const items = flatten(LIST.rows, counts, new Set());
    expect(items.map((item) => (item.kind === 'head' ? item.tier : null)).filter(Boolean)).toEqual([
      'strong',
      'worth',
      // `thin` has a count of 23 and no rows on this page. Its header is
      // drawn anyway — that is docs/16's signature interaction, not a bug.
      'thin',
    ]);
  });

  it('keeps a folded tier\u2019s header and drops only its rows', () => {
    const open = flatten(LIST.rows, counts, new Set());
    const folded = flatten(LIST.rows, counts, new Set(['strong'] as const));
    expect(folded.some((item) => item.kind === 'head' && item.tier === 'strong')).toBe(true);
    expect(folded.some((item) => item.kind === 'row' && item.tier === 'strong')).toBe(false);
    expect(folded.length).toBe(open.length - 2);
  });

  it('draws a tier with a count but no fetched rows, because the count is the point', () => {
    // 23 thin candidates are counted and none are on this page. docs/16's
    // declined tier has to be visible, and its number is what makes the
    // recommendations feel earned.
    const items = flatten(LIST.rows, counts, new Set(['thin'] as const));
    const head = items.find((item) => item.kind === 'head' && item.tier === 'thin');
    expect(head).toBeDefined();
    expect(head?.kind === 'head' ? head.count : 0).toBe(23);
  });
});

describe('navigation', () => {
  it('skips the headers', () => {
    const items = flatten(LIST.rows, counts, new Set());
    for (const index of selectable(items)) expect(items[index]?.kind).toBe('row');
  });

  it('shift+j lands on the first row of the next tier', () => {
    const items = flatten(LIST.rows, counts, new Set());
    const first = selectable(items)[0] ?? 0;
    const next = tierJump(items, first, 1);
    expect(items[next]?.kind).toBe('row');
    expect(items[next]?.tier).toBe('worth');
    // And from the last tier it stays put rather than wrapping: a wrap makes
    // `shift+j` ambiguous about whether anything happened.
    expect(tierJump(items, next, 1)).toBe(next);
  });
});

describe('reasonLine', () => {
  it('reads the reasons, in the order the scorer emitted them', () => {
    const row = LIST.rows[0] as ListRow;
    expect(reasonLine(row)).toBe(
      'same Go and Postgres stack · raised seed three weeks ago · hiring a backend engineer',
    );
  });

  it('says what is missing when there is no reason at all', () => {
    const row = LIST.rows[2] as ListRow;
    // An axis that abstained means InReach knows too little; none abstaining
    // means it knows enough and found nothing worth a letter. Two different
    // next steps, so two different sentences.
    expect(reasonLine({ ...row, reasons: [], abstentions: ['receptivity'] })).toMatch(
      /Not enough known about them yet/,
    );
    expect(reasonLine({ ...row, reasons: [], abstentions: [] })).toMatch(
      /Nothing strong enough to write about/,
    );
  });
});
