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
import { GATE_ORDER, TELEMETRY } from '../src/lib/api/gates';
import {
  DOCUMENT,
  DRAFT,
  EDITED,
  LIST,
  MAGIC_LINK,
  ME,
  OUTBOX,
  PERSON,
  QUEUE,
  THREADS,
} from '../src/stories/fixtures';

/**
 * `POST /draft/{id}/approve` has no fixture and needs none: nothing renders
 * its body. S4 reads only the 200-vs-409 distinction, and the Python contract
 * test covers the body. Named here rather than silently absent, so the
 * coverage assertion below stays a real assertion.
 *
 * `POST /profile/rescore` is the same: S2's "Look again" reads nothing from
 * the body and refetches the list, whose `scoring` says what happened.
 */
const NO_FIXTURE = ['POST /draft/{id}/approve', 'POST /profile/rescore'];

const FIXTURES: Record<string, unknown> = {
  'POST /auth/magic-link': MAGIC_LINK,
  'GET /me': ME,
  'GET /list': LIST,
  'POST /profile/document': DOCUMENT,
  'GET /queue': QUEUE,
  'GET /draft/{id}': DRAFT,
  'PATCH /draft/{id}/sentences/{n}': EDITED,
  'GET /person/{id}': PERSON,
  'GET /outbox': OUTBOX,
  'GET /threads': THREADS,
};

const ROUTE_KEYS: Record<string, string[]> = CONTRACT.routes;
const ROUTES = Object.keys(ROUTE_KEYS);

describe('the fixtures satisfy the API contract', () => {
  it.each(ROUTES.filter((r) => !NO_FIXTURE.includes(r)))('%s', (route) => {
    const fixture = FIXTURES[route] as Record<string, unknown>;
    const keys = ROUTE_KEYS[route] ?? [];
    expect(keys.length).toBeGreaterThan(0);
    expect(Object.keys(fixture)).toEqual(expect.arrayContaining(keys));
  });

  it('never names a telemetry gate as the reason a draft was refused', () => {
    // G3 and G4 always abstain, so `failed_gate` naming one is data the API
    // cannot produce. A fixture did produce it, and two gate rules certified
    // the screen that drew it in red. This is the assertion that would have
    // caught it; `expect()` cannot, because the key is present and is a
    // string.
    for (const draft of QUEUE.drafts) {
      if (draft.failed_gate === null) continue;
      expect(TELEMETRY.has(draft.failed_gate)).toBe(false);
      expect(GATE_ORDER).toContain(draft.failed_gate);
    }
  });

  it('accounts for every route in the contract', () => {
    expect([...Object.keys(FIXTURES), ...NO_FIXTURE].sort()).toEqual([...ROUTES].sort());
  });
});
