/**
 * S2 — the list. Tiers, not ranks; reason-first rows; the declined tier
 * visible and collapsed.
 *
 * **A row opens the person.** Clicking a row, or pressing Enter on it, goes to
 * S3, where the draft is written. The arrow keys move between rows the way
 * they move through any list, and focus follows them, so Enter is the
 * button's own and nothing here invents a key.
 *
 * **The declined tier is collapsed by default and the others are not**, which
 * is the one piece of state this screen keeps outside the URL. §6.1 puts
 * filter state in the URL; whether a tier is folded is not a filter — a
 * shared link should show the same candidates, and it does.
 *
 * **When nobody clears the bar, the screen says so.** A list whose only tier
 * is the folded one looks empty, and an empty list reads as broken. The
 * banner says why, offers the folded people anyway, and points at the résumé,
 * which is the input that changes the answer.
 */

import { keepPreviousData, useInfiniteQuery, useMutation } from '@tanstack/react-query';
import { Link, useNavigate, useSearch } from '@tanstack/react-router';
import { useVirtualizer } from '@tanstack/react-virtual';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Meter, Signal } from '../../components/atoms';
import { Refusal } from '../../components/Refusal';
import { api } from '../../lib/api/client';
import type { ListSearch } from '../../router';
import type { ListResponse, Tier } from '../../lib/api/schema';
import { useKeymap } from '../../lib/keyboard/useKeymap';
import {
  flatten,
  reasonLine,
  selectable,
  sizeOf,
  TIER_LABEL,
  TIER_NOTE,
  type Item,
} from './flatten';

const PAGE = 200;

/**
 * How often an empty list looks again. Scoring runs on the next tick after a
 * résumé is read, so the first answer is usually "nobody yet" and the real one
 * arrives a minute later. Without this the screen kept saying "Still looking"
 * until a reload, long after the people were there. Four seconds is the
 * interval the other waits in the client use (Review's count, S3's draft).
 */
export const STILL_LOOKING_POLL_MS = 4_000;

/**
 * What an unfiltered list with nobody scored is waiting for, if anything.
 *
 * - `scoring`: a sweep is queued or running, so people are on their way and
 *   the screen keeps looking.
 * - `found-nobody`: the last sweep finished and found no one. Nothing else is
 *   coming on its own, so polling would wait forever; the screen says so and
 *   offers to look again instead. This is the account whose résumé was read
 *   before the companies were, which the corpus growing later does not fix.
 *
 * `null` means there is a list to show, or a filter matched nobody, which is
 * an answer and not a wait.
 */
export type ListWait = 'scoring' | 'found-nobody' | null;

export function listWait(head: ListResponse | undefined, search: Record<string, unknown>): ListWait {
  if (!head || head.scored > 0) return null;
  if (Object.values(search).some((v) => v !== undefined && v !== '')) return null;
  return head.scoring ? 'scoring' : 'found-nobody';
}

export function ListScreen(): React.ReactNode {
  const search = useSearch({ from: '/' });
  const navigate = useNavigate();
  const scroller = useRef<HTMLDivElement | null>(null);
  const [collapsed, setCollapsed] = useState<ReadonlySet<Tier>>(new Set<Tier>(['thin']));
  const [at, setAt] = useState(0);

  const query = useInfiniteQuery({
    queryKey: ['list', search],
    // While a new search or filter loads, the last answer stays on screen
    // (dimmed) rather than the whole screen falling back to "Finding people",
    // which would unmount the search field mid-word.
    placeholderData: keepPreviousData,
    initialPageParam: 0,
    queryFn: ({ pageParam }) => api.list({ ...search, limit: PAGE, offset: pageParam }),
    getNextPageParam: (last: ListResponse, pages: ListResponse[]) => {
      const seen = pages.reduce((sum, page) => sum + page.rows.length, 0);
      return seen < last.total ? seen : undefined;
    },
    // Only while a sweep is still running for an empty list; once anyone is
    // scored, or the sweep has finished, the list stops asking. React Query
    // skips the interval while the tab is hidden, so a forgotten tab does not
    // keep calling the API.
    refetchInterval: (q) =>
      listWait(q.state.data?.pages[0], search) === 'scoring' ? STILL_LOOKING_POLL_MS : false,
  });

  const lookAgain = useMutation({
    mutationFn: () => api.rescore('rescore'),
    // The sweep is queued now, so the next answer says `scoring` and the
    // interval above takes over.
    onSuccess: () => query.refetch(),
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
      const target = items[next];
      if (target?.kind === 'row') {
        // After the virtualiser has drawn the row, not before: a row scrolled
        // in from off-screen does not exist until the next frame.
        requestAnimationFrame(() => document.getElementById(`row-${target.row.person_id}`)?.focus());
      }
      // The last page is fetched when selection reaches the end, not when a
      // scrollbar nears it: a keyboard user never scrolls.
      if (next >= indices.length - 4 && query.hasNextPage && !query.isFetchingNextPage) {
        void query.fetchNextPage();
      }
    },
    [items, at, virtual, query],
  );

  const openProfile = useCallback(
    (personId: string) => {
      void navigate({ to: '/person/$personId', params: { personId } });
    },
    [navigate],
  );

  const toggle = useCallback((tier: Tier) => {
    setCollapsed((was) => {
      const next = new Set(was);
      if (next.has(tier)) next.delete(tier);
      else next.add(tier);
      return next;
    });
  }, []);

  useKeymap('s2-list', {
    ArrowDown: { label: 'Next person', run: () => move(1), quiet: true },
    ArrowUp: { label: 'Previous person', run: () => move(-1), quiet: true },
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
  if (query.isError && !query.data) return <Refusal error={query.error} noun="list" />;

  if (!head) {
    return (
      <div className="empty">
        <h2>Finding people</h2>
        <p>Reading your résumé against everyone InReach knows about.</p>
      </div>
    );
  }

  const wait = listWait(head, search);
  if (wait === 'scoring') {
    return (
      <div className="empty" role="status" aria-live="polite">
        <h2>Still looking</h2>
        <p>
          People appear here a minute or two after your résumé is read. This page updates on its
          own; there is no need to reload.
        </p>
      </div>
    );
  }
  if (wait === 'found-nobody') {
    return (
      <div className="empty" role="status" aria-live="polite">
        <h2>Nobody yet</h2>
        <p>
          The last search found no one to rank against your résumé. InReach keeps reading new
          companies, so a search now can find people the last one could not.
        </p>
        <button
          type="button"
          className="btn btn--primary"
          onClick={() => lookAgain.mutate()}
          disabled={lookAgain.isPending}
        >
          {lookAgain.isPending ? 'Looking…' : 'Look again'}
        </button>
        {lookAgain.isError ? (
          <p className="quiet" role="alert">
            That did not go through. Try again in a moment.
          </p>
        ) : null}
      </div>
    );
  }

  const recommended = (head.tiers.strong ?? 0) + (head.tiers.worth ?? 0);
  const declined = head.tiers.thin ?? 0;
  const nobodyClears = recommended === 0 && declined > 0 && !search.tier;

  return (
    <div className="work work--list">
      <aside className="rail" aria-label="Search and filters">
        <SearchBox initial={search.q ?? ''} onSearch={(q) => setSearch({ q })} />

        <div>
          <h2>Match</h2>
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
          <h2>Show only</h2>
          <div className="chips">
            <button
              type="button"
              className="chip"
              aria-pressed={search.hiring === true}
              onClick={() => setSearch({ hiring: search.hiring ? undefined : true })}
            >
              Hiring now
            </button>
          </div>
          {/* docs/16's stage chip is absent on purpose; `margin/listing.py`
              says why — there is no stage column, and a filter that quietly
              meant something else would be worse than one that is missing. */}
        </div>

        {/* §7.7: "the weights are equal and the product says so". Written as
            the sentence it is, rather than three decimals and a yes/no. */}
        <p className="rail-note">
          {head.fitted
            ? 'Ranked by how well each person fits your résumé, what there is to write about, and how recently they have been active, weighted by the replies you have had so far.'
            : 'Ranked equally on how well each person fits your résumé, what there is to write about, and how recently they have been active.'}{' '}
          {`Someone needs at least ${head.tier_floors.min_reasons} good reasons before InReach suggests writing to them.`}
          {head.capped ? ` Showing the best ${head.cap}.` : ''}
        </p>
      </aside>
      <div className="list">
        {nobodyClears ? (
          <div className="banner list-banner" role="status">
            <span className="grow">
              {declined === 1
                ? 'The one person found is not a strong enough match to write to yet.'
                : `None of the ${declined} people found is a strong enough match to write to yet.`}{' '}
              Adding the skills and the kind of work you want to your résumé usually changes that.
            </span>
            {collapsed.has('thin') ? (
              <button type="button" className="btn btn--secondary" onClick={() => toggle('thin')}>
                Show them anyway
              </button>
            ) : null}
            <Link to="/intake" className="btn btn--primary">
              Edit your résumé
            </Link>
          </div>
        ) : null}
        {head.scored === 0 ? (
          // The rail stays, so the search that found nobody can be edited
          // rather than only thrown away.
          <div className="empty list-empty" role="status">
            <h2>Nobody matches these filters</h2>
            <p>Try a shorter search, or clear the filters to see everyone again.</p>
            <button
              type="button"
              className="btn btn--secondary"
              onClick={() => void navigate({ to: '/', search: {} })}
            >
              Clear filters
            </button>
          </div>
        ) : null}
        <div
          className="rows"
          ref={scroller}
          data-testid="rows"
          role="group"
          aria-label="People, strongest match first"
          aria-busy={query.isPlaceholderData}
          data-stale={query.isPlaceholderData ? '1' : '0'}
          hidden={head.scored === 0}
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
                      onFocus={() => setAt(v.index)}
                      onOpen={() => openProfile(item.row.person_id)}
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

/**
 * The search field. It applies itself a moment after typing stops, and at
 * once on Enter, so there is no key to learn and no button to find.
 */
function SearchBox({
  initial,
  onSearch,
}: {
  initial: string;
  onSearch: (q: string) => void;
}): React.ReactNode {
  const [value, setValue] = useState(initial);
  const latest = useRef(onSearch);
  latest.current = onSearch;
  const applied = useRef(initial);

  useEffect(() => {
    if (value.trim() === applied.current) return;
    const timer = window.setTimeout(() => {
      applied.current = value.trim();
      latest.current(value.trim());
    }, 350);
    return () => window.clearTimeout(timer);
  }, [value]);

  return (
    <div className="filterbox">
      <svg aria-hidden="true" viewBox="0 0 16 16" width="14" height="14">
        <circle cx="7" cy="7" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
        <path d="M10.5 10.5 14 14" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
      </svg>
      <input
        type="search"
        aria-label="Search people"
        placeholder="Search name, company or domain"
        value={value}
        onChange={(event) => setValue(event.currentTarget.value)}
        onKeyDown={(event) => {
          if (event.key === 'Enter') {
            applied.current = value.trim();
            latest.current(value.trim());
          }
          if (event.key === 'Escape') event.currentTarget.blur();
        }}
      />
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
        {item.collapsed ? 'Show' : 'Hide'}
      </button>
    </div>
  );
}

/** How sure the address is, in words a person would use. */
const ADDRESS_LABEL: Record<string, string> = {
  confirmed: 'Address confirmed',
  inferred: 'Address likely',
  guessed: 'Address guessed',
  unverifiable: 'Address unverified',
  suppressed: 'Opted out',
  bounced: 'Address bounced',
};

function Row({
  item,
  days,
  selected,
  onFocus,
  onOpen,
}: {
  item: Extract<Item, { kind: 'row' }>;
  days: number;
  selected: boolean;
  onFocus: () => void;
  onOpen: () => void;
}): React.ReactNode {
  const row = item.row;
  const place = [row.company.name, row.company.city].filter(Boolean).join(' · ');
  const address = row.has_address
    ? (ADDRESS_LABEL[row.address_status ?? ''] ?? 'Address found')
    : 'No address';
  return (
    <button
      type="button"
      className="row"
      id={`row-${row.person_id}`}
      data-on={selected ? '1' : '0'}
      data-tier={row.tier}
      onFocus={onFocus}
      onClick={onOpen}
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
            <Meter value={row.axes.fit.value} label="Fit with your résumé" />
          </span>
          <span className="axis">
            <Meter value={row.axes.warrant.value} label="Something to write about" />
          </span>
          <span className="axis">
            <Meter value={row.axes.receptivity.value} label="Recently active" />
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
          {address}
        </span>
      </span>
    </button>
  );
}
