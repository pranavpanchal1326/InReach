/**
 * The story fixtures, checked against the same contract the API is checked
 * against.
 *
 * `src/lib/api/contract.json` is read by three things now: `expect()` at
 * runtime, `api/tests/test_m7_contract.py` against the live application, and
 * this file against the fixtures. The third matters because the fixtures are
 * what rule 2 (axe) and rule 5 (visual baselines) actually render. A fixture
 * that has drifted from the real response shape makes both of those rules
 * pass about a screen that cannot exist — the worst kind of green.
 */

import { describe, expect, it } from 'vitest';
import CONTRACT from '../src/lib/api/contract.json';
import { DRAFT, LIST, ME, OUTBOX, QUEUE } from '../src/stories/fixtures';

/**
 * `POST /draft/{id}/approve` has no fixture and needs none: nothing renders
 * its body. S4 reads only the 200-vs-409 distinction, and the Python contract
 * test covers the body. Named here rather than silently absent, so the
 * coverage assertion below stays a real assertion.
 */
const NO_FIXTURE = ['POST /draft/{id}/approve'];

const FIXTURES: Record<string, unknown> = {
  'GET /me': ME,
  'GET /list': LIST,
  'GET /queue': QUEUE,
  'GET /draft/{id}': DRAFT,
  'GET /outbox': OUTBOX,
};

const { $comment: _comment, ...ROUTE_KEYS } = CONTRACT;
const ROUTES = Object.keys(ROUTE_KEYS);

describe('the fixtures satisfy the API contract', () => {
  it.each(ROUTES.filter((r) => !NO_FIXTURE.includes(r)))('%s', (route) => {
    const fixture = FIXTURES[route] as Record<string, unknown>;
    const keys = (ROUTE_KEYS as Record<string, string[]>)[route] ?? [];
    expect(keys.length).toBeGreaterThan(0);
    expect(Object.keys(fixture)).toEqual(expect.arrayContaining(keys));
  });

  it('accounts for every route in the contract', () => {
    expect([...Object.keys(FIXTURES), ...NO_FIXTURE].sort()).toEqual([...ROUTES].sort());
  });
});
