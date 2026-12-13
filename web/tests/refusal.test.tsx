/**
 * The three things the API can say to a screen, and what the screen says back.
 *
 * **Written against what the product actually said to a new user.** Signed
 * out, the list read *"The list did not load — Sign in with a magic link
 * (§11.2)."*; signed in with no profile, *"The list did not load — POST
 * /profile with résumé text first (§5.1)."* Both are the problem document's
 * own `detail`, which is addressed to whoever is reading a 401 or a 409, and
 * neither is addressed to the person looking at the screen. The second is
 * also untrue: the list loaded, and answered.
 *
 * These are the states a new account passes through in order, so they are
 * the states most likely to be seen and least likely to be tested — the
 * fixtures that the visual baselines and axe run against are all *loaded*
 * ones. Hence this file.
 *
 * `ApiError` is constructed directly rather than driven through `fetch`: the
 * status is the whole input, and a test that had to stage a 409 through the
 * network would be testing the staging.
 */

import { render, screen, waitFor } from '@testing-library/react';
import {
  RouterProvider,
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
} from '@tanstack/react-router';
import { describe, expect, it } from 'vitest';

import { Refusal } from '../src/components/Refusal';
import { ApiError } from '../src/lib/api/client';

/**
 * `Refusal` renders `<Link>`, which resolves its `href` from the router in
 * context, so there has to be one. `/connect` and `/intake` are declared
 * here as empty routes: the assertion is that the component points at those
 * two paths, and `tests/shell.test.tsx` is where the real router's routes
 * are the subject.
 */
function show(node: React.ReactNode): Promise<void> {
  const root = createRootRoute({ component: () => <>{node}</> });
  const router = createRouter({
    routeTree: root.addChildren([
      createRoute({ getParentRoute: () => root, path: '/', component: () => null }),
      createRoute({ getParentRoute: () => root, path: '/connect', component: () => null }),
      createRoute({ getParentRoute: () => root, path: '/intake', component: () => null }),
    ]),
    history: createMemoryHistory({ initialEntries: ['/'] }),
  });
  render(<RouterProvider router={router as never} />);
  return waitFor(() => {
    expect(document.body.textContent).not.toBe('');
  });
}

const problem = (status: number, title: string, detail: string): ApiError =>
  new ApiError(status, { title, detail, trace_id: 'tr_0123456789abcdef' });

describe('a 401', () => {
  it('asks the person to sign in, and links to where', async () => {
    await show(
      <Refusal
        error={problem(401, 'Unauthorised', 'Sign in to continue.')}
        noun="list"
      />,
    );
    expect(
      screen.getAllByRole('heading', { name: 'Your session has ended' }).length,
    ).toBeGreaterThan(0);
    // The shell swaps to the sign-in page on any 401; this is the moment in
    // between, and its one action is to get there.
    expect(screen.getAllByRole('button', { name: 'Sign in again' }).length).toBeGreaterThan(0);
  });

  it('does not put the problem document in front of the person', async () => {
    await show(<Refusal error={problem(401, 'Unauthorised', 'Sign in to continue.')} noun="list" />);
    expect(screen.queryByText('Sign in to continue.')).toBeNull();
    expect(screen.queryByText(/could not be loaded/)).toBeNull();
  });
});

describe("the list's 409", () => {
  it('is onboarding, not a conflict: it asks for the résumé', async () => {
    await show(
      <Refusal
        error={problem(409, 'No profile', 'No profile yet. POST /profile with your résumé text first: the list ranks every founder against it.')}
        noun="list"
      />,
    );
    expect(
      screen.getAllByRole('heading', { name: 'Add your résumé first' }).length,
    ).toBeGreaterThan(0);
    expect(screen.getAllByRole('link', { name: /résumé/i })[0]).toHaveAttribute('href', '/intake');
  });

  it('never shows an HTTP verb to someone who cannot type one', async () => {
    await show(
      <Refusal
        error={problem(409, 'No profile', 'No profile yet. POST /profile with your résumé text first: the list ranks every founder against it.')}
        noun="list"
      />,
    );
    expect(screen.queryByText(/\bPOST\b|\/profile/)).toBeNull();
    expect(screen.queryByText(/ranks every founder against it/)).toBeNull();
  });
});

describe('a 404', () => {
  it('says a draft is gone and points to Review, not at a retry', async () => {
    await show(
      <Refusal
        error={problem(404, 'No such draft', 'No draft 0000 readable by this user.')}
        noun="draft"
      />,
    );
    expect(
      screen.getAllByRole('heading', { name: 'This draft no longer exists' }).length,
    ).toBeGreaterThan(0);
    expect(screen.getAllByRole('link', { name: 'Go to Review' })[0]?.getAttribute('href')).toBe('/review');
    // Retrying cannot bring it back, and the API's detail is an id.
    expect(screen.queryByRole('button', { name: 'Try again' })).toBeNull();
    expect(screen.queryByText(/readable by this user/)).toBeNull();
  });

  it('says a founder is not in InReach and points to People', async () => {
    await show(<Refusal error={problem(404, 'No such person', 'No person x.')} noun="founder" />);
    expect(
      screen.getAllByRole('heading', { name: 'This founder is not in InReach' }).length,
    ).toBeGreaterThan(0);
    expect(screen.getAllByRole('link', { name: 'Go to People' })[0]?.getAttribute('href')).toBe('/');
  });

  it('does not call a founder\u2019s page yours when it fails for another reason', async () => {
    await show(<Refusal error={problem(500, 'Something went wrong', 'x')} noun="founder" />);
    expect(
      screen.getAllByRole('heading', { name: 'This founder\u2019s page could not be loaded' }).length,
    ).toBeGreaterThan(0);
  });
});

describe('anything else', () => {
  it('is still reported as the failure it is', async () => {
    // The risk in the two cases above is the opposite one: a real fault
    // dressed as a tidy empty state. A 500 must look like a 500.
    await show(<Refusal error={problem(500, 'The database is unreachable', 'Try again.')} noun="queue" />);
    expect(
      screen.getAllByRole('heading', { name: 'Your queue could not be loaded' }).length,
    ).toBeGreaterThan(0);
    expect(screen.getAllByText('The database is unreachable').length).toBeGreaterThan(0);
  });

  it('shows the trace id, which is the only thing a log can be searched by', async () => {
    await show(<Refusal error={problem(503, 'Degraded', 'No tick has succeeded.')} noun="outbox" />);
    expect(screen.getAllByText(/tr_0123456789abcdef/).length).toBeGreaterThan(0);
  });

  it('survives an error that is not an ApiError at all', async () => {
    // A `TypeError` from `fetch` — which is exactly how the broken
    // idempotency key arrived — is not a problem document and must not
    // render as a blank screen.
    await show(<Refusal error={new TypeError('Failed to fetch')} noun="list" />);
    expect(screen.getAllByText('Failed to fetch').length).toBeGreaterThan(0);
  });
});
