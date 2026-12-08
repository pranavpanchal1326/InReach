/**
 * The list is one flat array of items, not three arrays of rows.
 *
 * **Why flat.** §5.2's screen is three tiers with headers between them and
 * one scroll position over the whole thing. A virtualiser per tier would mean
 * three scroll containers, three measurement caches, and a `j` at the bottom
 * of `strong` that moves nothing. Flattening the headers into the item stream
 * makes the whole screen one virtual list, which is also what makes the
 * 220,347-row claim in §5.2 testable: `tests/s2-virtual.test.tsx` flattens
 * that many rows and asserts the DOM holds tens of nodes.
 *
 * **Why the declined tier is in the array even when collapsed.** docs/16's
 * signature interaction: "`THIN EVIDENCE · 23 — we don't recommend writing`
 * is collapsed but present". Collapsed drops its rows, never its header.
 */

import type { ListRow, Tier } from '../../lib/api/schema';

export const TIER_ORDER: readonly Tier[] = ['strong', 'worth', 'thin'] as const;

export const TIER_LABEL: Record<Tier, string> = {
  // Sentence case, not docs/16's capitals: §3.8 bans `text-transform:
  // uppercase` and rule 1 enforces it on the stylesheet, so writing the
  // capitals into the string would be the same decision smuggled past the
  // gate as content.
  strong: 'Strong match',
  worth: 'Worth a look',
  thin: 'Thin evidence',
};

export const TIER_NOTE: Record<Tier, string | null> = {
  strong: null,
  worth: null,
  thin: 'we don’t recommend writing',
};

export type Item =
  | { kind: 'head'; tier: Tier; count: number; collapsed: boolean; key: string }
  | { kind: 'row'; tier: Tier; row: ListRow; key: string };

export const HEAD_HEIGHT = 36;
export const ROW_HEIGHT = 56;

export function flatten(
  rows: readonly ListRow[],
  counts: Record<Tier, number>,
  collapsed: ReadonlySet<Tier>,
): Item[] {
  const items: Item[] = [];
  for (const tier of TIER_ORDER) {
    const own = rows.filter((row) => row.tier === tier);
    // A tier with a count of zero and no rows is not drawn at all. An empty
    // header would read as "we found none", which is true, but docs/16's
    // empty state does that job with the filter that excluded them.
    const count = counts[tier] ?? own.length;
    if (count === 0 && own.length === 0) continue;
    const isCollapsed = collapsed.has(tier);
    items.push({ kind: 'head', tier, count, collapsed: isCollapsed, key: `head:${tier}` });
    if (isCollapsed) continue;
    for (const row of own) {
      items.push({ kind: 'row', tier, row, key: `row:${row.person_id}` });
    }
  }
  return items;
}

export function sizeOf(item: Item | undefined): number {
  return item?.kind === 'head' ? HEAD_HEIGHT : ROW_HEIGHT;
}

/** Indices of the selectable items. `j`/`k` walk these; headers are skipped. */
export function selectable(items: readonly Item[]): number[] {
  const out: number[] = [];
  for (let i = 0; i < items.length; i += 1) {
    if (items[i]?.kind === 'row') out.push(i);
  }
  return out;
}

/** The first row of the next (or previous) tier. `shift+j`/`shift+k`. */
export function tierJump(items: readonly Item[], from: number, direction: 1 | -1): number {
  const here = items[from];
  const tierNow = here?.tier;
  const order = direction === 1 ? TIER_ORDER : [...TIER_ORDER].reverse();
  const at = order.indexOf(tierNow ?? 'strong');
  for (const tier of order.slice(at + 1)) {
    const found = items.findIndex((item) => item.kind === 'row' && item.tier === tier);
    if (found !== -1) return found;
  }
  return from;
}

/**
 * The row's own argument, reason-first (§5.2, docs/16).
 *
 * Joined with ` · ` and capped at three, because the row is one line and a
 * fourth reason is the one nobody reads. The reasons arrive weight-ordered
 * per axis from `rank.score_many`; re-sorting here would disagree with the
 * order S4's evidence rail shows for the same person.
 */
export function reasonLine(row: ListRow, limit = 3): string {
  const texts = row.reasons.map((reason) => reason.text).filter(Boolean);
  if (texts.length === 0) {
    // Not an empty string. A row with no reasons is in `thin` by §7.7's
    // `MIN_REASONS_TO_RECOMMEND`, and saying so is the diagnosis docs/16's
    // declined tier exists to show.
    return row.abstentions.length > 0
      ? `no reason on ${row.abstentions.join(', ')} — nothing to say yet`
      : 'no reason strong enough to write about';
  }
  return texts.slice(0, limit).join(' · ');
}
