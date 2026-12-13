/**
 * The route tree. §6.1: "Typed routes and typed search params; the list
 * screen's filter state belongs in the URL."
 *
 * `validateSearch` on `/` is what makes that true rather than aspirational:
 * the four filters the route supports are parsed here, an unknown tier is
 * dropped rather than sent to the API (which would answer 422), and
 * `useSearch` in the screen is typed from this declaration.
 *
 * **S4 is lazy and the list is not.** §6.4 budgets the initial route at
 * 180 kB gzip, and the review screen pulls the serif, the segmentation code
 * and the mutation surface that the list does not need. `lazyRouteComponent`
 * puts it in its own chunk, which `scripts/budgets.mjs` measures separately.
 */

import {
  createRootRoute,
  createRoute,
  createRouter,
  lazyRouteComponent,
  Link,
  type RouterHistory,
} from '@tanstack/react-router';
import { Shell } from './Shell';
import { ListScreen } from './screens/s2-list/ListScreen';
import type { Tier } from './lib/api/schema';

const TIERS: readonly string[] = ['strong', 'worth', 'thin'];

export interface ListSearch {
  tier?: Tier;
  q?: string;
  sector?: string;
  city?: string;
  hiring?: boolean;
}

/**
 * An address no route answers: an old bookmark, a mistyped link, a draft
 * link from an email after the draft is gone. The router's default here is
 * the bare words "Not Found" in the corner of an empty panel; this keeps the
 * sidebar, says what happened in a sentence, and offers the way back.
 */
function NotFound(): React.ReactNode {
  return (
    <div className="empty">
      <h2>This page does not exist</h2>
      <p>The link may be old or mistyped. Everything in InReach is reachable from the sidebar.</p>
      <Link to="/" className="btn btn--secondary">
        Go to People
      </Link>
    </div>
  );
}

const rootRoute = createRootRoute({ component: Shell, notFoundComponent: NotFound });

const listRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/',
  component: ListScreen,
  validateSearch: (raw: Record<string, unknown>): ListSearch => {
    const tier = typeof raw['tier'] === 'string' && TIERS.includes(raw['tier']) ? (raw['tier'] as Tier) : undefined;
    const text = (key: string): string | undefined => {
      const value = raw[key];
      return typeof value === 'string' && value.trim() ? value.trim() : undefined;
    };
    const search: ListSearch = {};
    if (tier) search.tier = tier;
    const q = text('q');
    if (q) search.q = q;
    const sector = text('sector');
    if (sector) search.sector = sector;
    const city = text('city');
    if (city) search.city = city;
    if (raw['hiring'] === true || raw['hiring'] === 'true') search.hiring = true;
    return search;
  },
});

const queueRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/review',
  component: lazyRouteComponent(() => import('./screens/s4-review/QueueScreen'), 'QueueScreen'),
});

const draftRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/draft/$draftId',
  component: lazyRouteComponent(() => import('./screens/s4-review/route'), 'DraftRoute'),
});

const personRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/person/$personId',
  component: lazyRouteComponent(() => import('./screens/s3-profile/route'), 'PersonRoute'),
});

const outboxRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/outbox',
  component: lazyRouteComponent(() => import('./screens/s5-outbox/OutboxScreen'), 'OutboxScreen'),
});

/**
 * S0. Lazy like the rest, and deliberately **not** the index route.
 *
 * Making it the index would put the sign-in form in the initial chunk that
 * §6.4 budgets at 180 kB — paid for on every visit by everybody already
 * signed in, which is almost every visit. The screen that needs it reads a
 * `401` and is one navigation away.
 */
const connectRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/connect',
  component: lazyRouteComponent(() => import('./screens/s0-connect/ConnectScreen'), 'ConnectScreen'),
});

/**
 * S1. §5.1's intake — the screen that gives §7.7 something to rank against.
 */
const intakeRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/intake',
  component: lazyRouteComponent(() => import('./screens/s1-intake/IntakeScreen'), 'IntakeScreen'),
});

/** S8. §11.6's settings, which decide when and how much this account sends. */
const settingsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/settings',
  component: lazyRouteComponent(
    () => import('./screens/s8-settings/SettingsScreen'),
    'SettingsScreen',
  ),
});

const routeTree = rootRoute.addChildren([
  listRoute,
  queueRoute,
  draftRoute,
  personRoute,
  outboxRoute,
  connectRoute,
  intakeRoute,
  settingsRoute,
]);

/**
 * A router over the one route tree.
 *
 * It is a factory and not only the singleton below because the screen stories
 * mount the same tree on a memory history (`src/stories/harness.tsx`): rule 2
 * runs axe over the real routes, not over a second copy of them wired up for
 * testing. A story that rendered a screen outside its route would not see the
 * search params, which is where S2 keeps its filters.
 */
export function createAppRouter(history?: RouterHistory) {
  return createRouter({ routeTree, defaultPreload: 'intent', ...(history ? { history } : {}) });
}

export const router = createAppRouter();

declare module '@tanstack/react-router' {
  interface Register {
    router: typeof router;
  }
}
