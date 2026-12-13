/**
 * S2 — the list. Tiers, not ranks; reason-first rows; the declined tier
 * visible and collapsed.
 *
 * Three things here are not obvious from docs/16.
 *
 * **`Enter` does not open a profile.** docs/16 maps `enter` to the profile
 * screen, which is S3, which M7 does not ship (docs/16's own "what gets built,
 * honestly" puts S3 after S2 and S4). A key bound to a screen that does not
 * exist is worse than a key bound to the next real step, so `Enter` opens the
 * row's draft when it has one and says `d` otherwise.
 *
 * **`x` is not bound.** docs/16's `x` is "dismiss (which is a training label,
 * not a hide)" — a label the ranker learns from. There is no route that
 * records one, and a key that threw the label away while looking like it
 * stored it would be the worst of the three options. It is in
 * `docs/00-open-gaps.md` instead.
 *
 * **The declined tier is collapsed by default and the others are not**, which
 * is the one piece of state this screen keeps outside the URL. §6.1 puts
 * filter state in the URL; whether a tier is folded is not a filter — a
 * shared link should show the same candidates, and it does.
 */

import { useInfiniteQuery } from '@tanstack/react-query';
import { useNavigate, useSearch } from '@tanstack/react-router';
import { useVirtualizer } from '@tanstack/react-virtual';
import { useCallback, useMemo, useRef, useState } from 'react';
import { Meter, Pill, Signal } from '../../components/atoms';
import { Refusal } from '../../components/Refusal';
import { api } from '../../lib/api/client';
import type { ListSearch } from '../../router';
import type { ListResponse, Tier } from '../../lib/api/schema';
import { useKeymap } from '../../lib/keyboard/useKeymap';
import { useToast } from '../../components/Toast';
import {
  flatten,
  reasonLine,
  selectable,
  sizeOf,
  tierJump,
  TIER_LABEL,
  TIER_NOTE,
  type Item,
} from './flatten';

const PAGE = 200;

export function ListScreen(): React.ReactNode {
  const search = useSearch({ from: '/' });
  const navigate = useNavigate();
  const say = useToast();
  const scroller = useRef<HTMLDivElement | null>(null);
  const filter = useRef<HTMLInputElement | null>(null);
  const [collapsed, setCollapsed] = useState<ReadonlySet<Tier>>(new Set<Tier>(['thin']));
  const [at, setAt] = useState(0);

  const query = useInfiniteQuery({
    queryKey: ['list', search],
    initialPageParam: 0,
    queryFn: ({ pageParam }) => api.list({ ...search, limit: PAGE, offset: pageParam }),
    getNextPageParam: (last: ListResponse, pages: ListResponse[]) => {
      const seen = pages.reduce((sum, page) => sum + page.rows.length, 0);
      return seen < last.total ? seen : undefined;
    },
  });

  const head = query.data?.pages[0];
  const rows = useMemo(
    () => (query.data?.pages ?? []).flatMap((page) => page.rows),
    [query.data],
  );
  const items = useMemo(
    () => flatten(rows, head?.tiers ?? { strong: 0, worth: 0, thin: 0 }, collapsed),
    [rows, head?.tiers, collapsed],
  );

  const virtual = useVirtualizer({
    count: items.length,
    getScrollElement: () => scroller.current,
    estimateSize: (index) => sizeOf(items[index]),
    overscan: 8,
    getItemKey: (index) => items[index]?.key ?? index,
  });

  const move = useCallback(
    (direction: 1 | -1) => {
      const indices = selectable(items);
      if (indices.length === 0) return;
      const here = indices.indexOf(at);
      const next = indices[Math.min(indices.length - 1, Math.max(0, here + direction))];
      if (next === undefined) return;
      setAt(next);
      virtual.scrollToIndex(next, { align: 'auto' });
      // The last page is fetched when selection reaches the end, not when a
      // scrollbar nears it: a keyboard user never scrolls.
      if (next >= indices.length - 4 && query.hasNextPage && !query.isFetchingNextPage) {
        void query.fetchNextPage();
      }
    },
    [items, at, virtual, query],
  );

  const jump = useCallback(
    (direction: 1 | -1) => {
      const next = tierJump(items, at, direction);
      setAt(next);
      virtual.scrollToIndex(next, { align: 'center' });
    },
    [items, at, virtual],
  );

  const current = items[at];
  const currentRow = current?.kind === 'row' ? current.row : undefined;

  /**
   * What a screen reader hears when `j` moves.
   *
   * S2's rows are `<button>`s in a plain container, not a `listbox` of
   * `option`s, so there is no `aria-activedescendant` to follow — and that is
   * deliberate: the tier headers carry a fold control, and a `listbox` whose
   * children include a button fails `aria-required-children`. §6.5 asks for
   * `aria-activedescendant` on *the letter*, where every child is a line and
   * the role fits; here the same obligation is met by announcing the move.
   */
  const announcement = currentRow
    ? `${selectable(items).indexOf(at) + 1} of ${selectable(items).length}. ` +
      `${TIER_LABEL[currentRow.tier]}. ${currentRow.name}. ${reasonLine(currentRow, 2)}`
    : '';

  const open = useCallback(() => {
    if (!currentRow) return;
    if (currentRow.draft) {
      void navigate({ to: '/draft/$draftId', params: { draftId: currentRow.draft.draft_id } });
      return;
    }
    say(`No draft for ${currentRow.name} yet — press d to write one`);
  }, [currentRow, navigate, say]);

  const draft = useCallback(async () => {
    if (!currentRow) return;
    if (!currentRow.has_address) {
      say(`No address found for ${currentRow.name}, so there is nobody to write to yet`);
      return;
    }
    try {
      await api.fill(
        { count: 1, person_ids: [currentRow.person_id] },
        `fill:${currentRow.person_id}`,
      );
      say(`Queued a draft for ${currentRow.name}`);
      await query.refetch();
    } catch (error) {
      say(error instanceof Error ? error.message : 'Could not queue a draft');
    }
  }, [currentRow, say, query]);

  const toggle = useCallback((tier: Tier) => {
    setCollapsed((was) => {
      const next = new Set(was);
      if (next.has(tier)) next.delete(tier);
      else next.add(tier);
      return next;
    });
  }, []);

  useKeymap('s2-list', {
    j: { label: 'Next', run: () => move(1) },
    k: { label: 'Previous', run: () => move(-1) },
    ArrowDown: { label: 'Next', run: () => move(1), quiet: true },
    ArrowUp: { label: 'Previous', run: () => move(-1), quiet: true },
    'Shift+j': { label: 'Next tier', run: () => jump(1) },
    'Shift+k': { label: 'Previous tier', run: () => jump(-1) },
    Enter: { label: 'Open draft', run: open },
    p: {
      label: 'Open profile',
      run: () => {
        if (currentRow) {
          void navigate({ to: '/person/$personId', params: { personId: currentRow.person_id } });
        }
      },
    },
    d: { label: 'Write a draft', run: () => void draft() },
    '/': { label: 'Filter', run: () => filter.current?.focus() },
    t: {
      label: 'Fold declined tier',
      run: () => toggle('thin'),
    },
  });

  /**
   * Writes one filter into the URL, and *deletes* the key when it is cleared.
   *
   * Setting it to `undefined` would be the obvious thing and is wrong twice:
   * `exactOptionalPropertyTypes` makes `{ tier: undefined }` a different type
   * from `{}`, and TanStack serialises the first as `?tier=` — which the API
   * reads as the empty string and answers 422. Deleting is the only spelling
   * that round-trips.
   */
  const setSearch = (patch: Record<string, string | boolean | undefined>): void => {
    void navigate({
      to: '/',
      search: (was: ListSearch) => {
        const next: Record<string, unknown> = { ...was };
        for (const [key, value] of Object.entries(patch)) {
          if (value === undefined || value === '' || value === false) delete next[key];
          else next[key] = value;
        }
        return next as ListSearch;
      },
    });
  };

  // Two of the three answers here are onboarding, not failure: a 401 is
  // "sign in" and the route's 409 is "no profile yet". `Refusal` is where
  // that distinction lives, for all four screens that make it.
  if (query.isError) return <Refusal error={query.error} noun="list" />;

  if (!head) {
    return (
      <div className="empty">
        <h2>Scoring</h2>
        <p>Reading your profile against the candidate set.</p>
      </div>
    );
  }

  if (head.scored === 0) {
    // docs/16's empty state: "no candidates — which filter excluded them,
    // with a one-key undo".
    const active = Object.entries(search).filter(([, v]) => v !== undefined && v !== '');
    return (
      <div className="empty">
        <h2>No candidates</h2>
        <p>
          {active.length === 0
            ? 'Nothing is scored yet. The retrieve and score stages run on a tick.'
            : `Excluded by ${active.map(([k, v]) => `${k} = ${String(v)}`).join(', ')}.`}
        </p>
        {active.length > 0 ? (
          <button
            type="button"
            className="btn btn--secondary"
            onClick={() => void navigate({ to: '/', search: {} })}
          >
            Clear filters
          </button>
        ) : null}
      </div>
    );
  }

  return (
    <div className="work work--list">
      <aside className="rail" aria-label="Tiers and filters">
        <div className="filterbox">
          <span aria-hidden="true" className="mono">
            /
          </span>
          <input
            ref={filter}
            type="search"
            aria-label="Filter candidates"
            placeholder="Name, company, domain"
            defaultValue={search.q ?? ''}
            onKeyDown={(event) => {
              if (event.key === 'Enter') setSearch({ q: event.currentTarget.value });
              if (event.key === 'Escape') event.currentTarget.blur();
            }}
          />
        </div>

        <div>
          <h2>Tiers</h2>
          <div className="tierlist">
            {(['strong', 'worth', 'thin'] as Tier[]).map((tier) => (
              <button
                type="button"
                key={tier}
                aria-pressed={search.tier === tier}
                onClick={() => setSearch({ tier: search.tier === tier ? undefined : tier })}
              >
                {TIER_LABEL[tier]}
                <span className="n mono">{head.tiers[tier] ?? 0}</span>
              </button>
            ))}
          </div>
        </div>

        <div>
          <h2>Filters</h2>
          <div className="chips">
            <button
              type="button"
              className="chip"
              aria-pressed={search.hiring === true}
              onClick={() => setSearch({ hiring: search.hiring ? undefined : true })}
            >
              hiring
            </button>
            {head.capped ? <Pill tone="warn">top {head.cap} scored</Pill> : null}
          </div>
          {/* docs/16's stage chip is absent on purpose; `margin/listing.py`
              says why — there is no stage column, and a filter that quietly
              meant something else would be worse than one that is missing. */}
        </div>

        <div>
          <h2>Weights</h2>
          {/* §7.7: "the weights are equal and the product says so in S2's
              tooltip". This is that, written out rather than hidden in a
              hover — a tooltip nobody opens is not a disclosure. */}
          <div className="check">
            <span className="k">fit · warrant · receptivity</span>
            <span className="v">
              {['fit', 'warrant', 'receptivity']
                .map((axis) => (head.weights[axis] ?? 0).toFixed(2))
                .join(' · ')}
            </span>
          </div>
          <div className="check">
            <span className="k">Fitted to outcomes</span>
            <span className="v">{head.fitted ? 'yes' : 'no'}</span>
          </div>
          <div className="check">
            <span className="k">Reasons to recommend</span>
            <span className="v">{head.tier_floors.min_reasons}</span>
          </div>
        </div>
      </aside>
      <div className="list">
        <p className="visually-hidden" role="status" aria-live="polite">
          {announcement}
        </p>
        <div
          className="rows"
          ref={scroller}
          data-testid="rows"
          role="group"
          aria-label="Candidates, strongest tier first"
        >
          <div
            className="rows-inner"
            style={{ '--rows-height': `${virtual.getTotalSize()}px` } as React.CSSProperties}
          >
            {virtual.getVirtualItems().map((v) => {
              const item = items[v.index];
              if (!item) return null;
              return (
                <div
                  className="virtual-row"
                  key={v.key}
                  style={{ '--row-y': `${v.start}px` } as React.CSSProperties}
                  ref={virtual.measureElement}
                  data-index={v.index}
                >
                  {item.kind === 'head' ? (
                    <TierHead item={item} onToggle={() => toggle(item.tier)} />
                  ) : (
                    <Row
                      item={item}
                      days={head.signal_days}
                      selected={v.index === at}
                      onSelect={() => setAt(v.index)}
                      onOpen={open}
                    />
                  )}
                </div>
              );
            })}
          </div>
        </div>
      </div>

    </div>
  );
}

function TierHead({
  item,
  onToggle,
}: {
  item: Extract<Item, { kind: 'head' }>;
  onToggle: () => void;
}): React.ReactNode {
  const note = TIER_NOTE[item.tier];
  return (
    <div className="tierhead">
      <span>{TIER_LABEL[item.tier]}</span>
      <span className="n">{item.count}</span>
      {note ? <span className="note">{note}</span> : null}
      <button type="button" onClick={onToggle} aria-expanded={!item.collapsed}>
        {item.collapsed ? 'show' : 'hide'}
      </button>
    </div>
  );
}

function Row({
  item,
  days,
  selected,
  onSelect,
  onOpen,
}: {
  item: Extract<Item, { kind: 'row' }>;
  days: number;
  selected: boolean;
  onSelect: () => void;
  onOpen: () => void;
}): React.ReactNode {
  const row = item.row;
  const place = [row.company.name, row.company.city].filter(Boolean).join(' · ');
  return (
    <button
      type="button"
      className="row"
      id={`row-${row.person_id}`}
      data-on={selected ? '1' : '0'}
      data-tier={row.tier}
      onClick={onSelect}
      onDoubleClick={onOpen}
    >
      <span>
        <span className="why">{reasonLine(row)}</span>
        <span className="who">
          <b>{row.name}</b>
          <span>{[row.role, place].filter(Boolean).join(' · ')}</span>
        </span>
      </span>
      <span className="trail">
        <span className="axes">
          <span className="axis">
            <Meter value={row.axes.fit.value} label="fit" />
          </span>
          <span className="axis">
            <Meter value={row.axes.warrant.value} label="warrant" />
          </span>
          <span className="axis">
            <Meter value={row.axes.receptivity.value} label="receptivity" />
          </span>
        </span>
        <Signal series={row.signal} days={days} label={`${row.name} activity`} />
        <span
          className={row.has_address ? 'addr' : 'addr addr--none'}
          title={
            row.has_address && !row.sendable
              ? 'A pattern guess: a letter can be drafted, and is not sent until the address is confirmed'
              : undefined
          }
        >
          {row.has_address ? (row.address_status ?? 'found') : 'no address'}
        </span>
      </span>
    </button>
  );
}
