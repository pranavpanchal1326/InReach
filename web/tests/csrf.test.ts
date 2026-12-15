/**
 * §11.2's double submit, from the half that has to remember it.
 *
 * The backend's check is `margin/perimeter.py` and
 * `api/tests/test_m11_perimeter.py` proves it refuses. These tests cover the
 * failure that pairs with it and is invisible from the Python side: the
 * client not echoing the cookie. That combination is green on both sides
 * independently and a 403 on every approve in a real browser, which is the
 * kind of defect an integration seam produces and neither suite's fixtures
 * can see.
 */
import { afterEach, describe, expect, it, vi } from 'vitest';

import { api, csrfToken } from '../src/lib/api/client';

/** Clears whatever a test set, so cookie state never leaks between them. */
function clearCookies(): void {
  for (const part of document.cookie.split(';')) {
    const name = part.split('=')[0]?.trim();
    if (name) document.cookie = `${name}=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/`;
  }
}

/** Captures the one request the call under test makes. */
const APPROVED = { draft_id: 'draft-1', state: 'approved', outbox: [] };
const LISTED = {
  tiers: {},
  rows: [],
  total: 0,
  scored: 0,
  scoring: false,
  capped: false,
  tier_floors: {},
  weights: {},
};

function stubFetch(body: unknown = APPROVED): {
  headers: () => Record<string, string>;
  method: () => string;
} {
  let init: RequestInit = {};
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, got: RequestInit) => {
      init = got;
      return { ok: true, status: 200, text: async () => JSON.stringify(body) } as Response;
    }),
  );
  return {
    headers: () => (init.headers ?? {}) as Record<string, string>,
    method: () => String(init.method),
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
  clearCookies();
});

describe('csrfToken', () => {
  it('reads the cookie by its suffix, not by a hard-coded name', () => {
    // The backend derives the name from SESSION_COOKIE so two deployments on
    // one domain cannot hand each other a token that will not match. A
    // literal in the client would be a third place to change.
    document.cookie = 'inreach_prod_session_csrf=abc123; path=/';
    expect(csrfToken()).toBe('abc123');
  });

  it('is empty when there is no csrf cookie', () => {
    document.cookie = 'margin_session=opaque; path=/';
    expect(csrfToken()).toBe('');
  });

  it('is not confused by another cookie whose value contains the suffix', () => {
    document.cookie = 'tracking=not_csrf; path=/';
    expect(csrfToken()).toBe('');
  });

  it('decodes a percent-encoded value', () => {
    document.cookie = `margin_session_csrf=${encodeURIComponent('a+b/c=')}; path=/`;
    expect(csrfToken()).toBe('a+b/c=');
  });
});

describe('the fetch wrapper', () => {
  it('echoes the csrf cookie on a mutation', async () => {
    document.cookie = 'margin_session_csrf=tok-42; path=/';
    const seen = stubFetch();
    await api.approve('draft-1', 'key-1');
    expect(seen.method()).toBe('POST');
    expect(seen.headers()['X-CSRF-Token']).toBe('tok-42');
  });

  it('still sends the idempotency key with it', async () => {
    document.cookie = 'margin_session_csrf=tok-42; path=/';
    const seen = stubFetch();
    await api.approve('draft-1', 'key-1');
    // Derived from `key-1` rather than equal to it: the key is hashed into a
    // legal header value before it is sent, because a key built out of text
    // a person typed is not one. `tests/idempotency-key.test.ts` specifies
    // that derivation; here it matters only that the action is still
    // identifiable and that a key is sent at all.
    expect(seen.headers()['Idempotency-Key']).toMatch(/^key-1\.[0-9a-f]{16}$/);
  });

  it('sends no csrf header on a GET', async () => {
    // A safe method needs none, and sending one would widen what the header
    // means for no reason.
    document.cookie = 'margin_session_csrf=tok-42; path=/';
    const seen = stubFetch(LISTED);
    await api.list();
    expect(seen.headers()['X-CSRF-Token']).toBeUndefined();
  });

  it('omits the header entirely when signed out rather than sending an empty one', async () => {
    // An empty header would be refused as a CSRF failure, which is the wrong
    // sentence to show somebody who is merely signed out.
    const seen = stubFetch();
    await api.approve('draft-1', 'key-1');
    expect('X-CSRF-Token' in seen.headers()).toBe(false);
  });
});
