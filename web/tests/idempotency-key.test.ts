/**
 * The `Idempotency-Key` has to be a value a browser will send.
 *
 * **This file exists because the product's own résumé upload was broken for
 * every user and both suites were green.** S1 built its key out of the first
 * 64 characters of the résumé so a double submit would be one intake. Those
 * characters contain a newline; a newline terminates a header. A real browser
 * refuses the request before it leaves — `TypeError: Failed to execute
 * 'fetch' on 'Window': Invalid value` — and the screen showed a `TypeError`
 * where it meant to show a profile.
 *
 * jsdom's `fetch` does not enforce RFC 9110's grammar, so no amount of
 * component testing could see it. These tests assert the grammar directly,
 * which is the only form of the check that does not depend on the test
 * environment being as strict as Chrome.
 *
 * The inputs below are the shapes real callers pass: a pasted résumé
 * (newlines), a `JSON.stringify` of something a person typed (any script at
 * all), and a key with no upper bound on its length.
 */
import { afterEach, describe, expect, it, vi } from 'vitest';

import { api, headerSafeKey } from '../src/lib/api/client';

/**
 * RFC 9110 §5.5 field-value, for a single-line value with no obsolete
 * folding: visible ASCII only. This is the grammar Chrome enforces and jsdom
 * does not.
 */
const LEGAL_HEADER_VALUE = /^[\x21-\x7e]+$/;

const RESUME = [
  'Aarav Mehta',
  'Mumbai, India | aarav.mehta@example.in',
  '',
  'EDUCATION',
  'Indian Institute of Technology Bombay — B.Tech, Computer Science, 2023.',
].join('\n');

function stubFetch(body: unknown): { headers: () => Record<string, string> } {
  let init: RequestInit = {};
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, got: RequestInit) => {
      init = got;
      return { ok: true, status: 200, text: async () => JSON.stringify(body) } as Response;
    }),
  );
  return { headers: () => (init.headers ?? {}) as Record<string, string> };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('headerSafeKey', () => {
  it('turns a pasted résumé into a legal header value', () => {
    expect(headerSafeKey(`intake:${RESUME.length}:${RESUME.slice(0, 64)}`)).toMatch(
      LEGAL_HEADER_VALUE,
    );
  });

  it('survives a script no header may carry', () => {
    // Devanagari, an em dash and a tab: all legal in a résumé, none legal in
    // a header. The product is built for Indian founders, so this is the
    // ordinary case rather than the adversarial one.
    expect(headerSafeKey('intake:9:आरव मेहता\t— IIT')).toMatch(LEGAL_HEADER_VALUE);
  });

  it('is bounded, however long the key it was given', () => {
    expect(headerSafeKey('correct:' + 'x'.repeat(100_000))).toHaveLength(96);
  });

  it('is stable — the same action twice is the same key', () => {
    expect(headerSafeKey(`intake:${RESUME}`)).toBe(headerSafeKey(`intake:${RESUME}`));
  });

  it('separates two keys that differ only where the sanitising bites', () => {
    // The whole point of hashing the *original*: `a\nb` and `a\tb` both
    // sanitise to `a-b`, and collapsing them would silently make a second,
    // different intake look like a retry of the first.
    expect(headerSafeKey('intake:a\nb')).not.toBe(headerSafeKey('intake:a\tb'));
  });

  it('keeps the action readable, so a log still says what it was', () => {
    expect(headerSafeKey('approve:draft-1')).toMatch(/^approve:draft-1\./);
  });
});

describe('every mutation this client makes', () => {
  it('sends a résumé intake a browser will accept', async () => {
    const seen = stubFetch({ version: 1, fields: [], samples_read: 0 });
    await api.intake(
      RESUME,
      ['one line', 'two line'],
      `intake:${RESUME.length}:${RESUME.slice(0, 64)}`,
    );
    expect(seen.headers()['Idempotency-Key']).toMatch(LEGAL_HEADER_VALUE);
  });

  it('sends a correction a browser will accept', async () => {
    const seen = stubFetch({ version: 2 });
    const corrections = [{ field: 'employers', value: 'Razorpay — पेमेंट्स', verdict: 'wrong' }];
    await api.correctProfile(corrections as never, `correct:${JSON.stringify(corrections)}`);
    expect(seen.headers()['Idempotency-Key']).toMatch(LEGAL_HEADER_VALUE);
  });

  it('sends a settings patch a browser will accept', async () => {
    const seen = stubFetch({});
    const patch = { signature: 'Aarav\n— Bengaluru' };
    await api.saveSettings(patch as never, `settings:${JSON.stringify(patch)}`);
    expect(seen.headers()['Idempotency-Key']).toMatch(LEGAL_HEADER_VALUE);
  });

  it('sends a sign-in request a browser will accept', async () => {
    const seen = stubFetch({
      issued: true,
      expires_at: '2026-12-09T00:00:00Z',
      delivery: 'none',
      trace_id: 'tr_0000000000000000',
    });
    await api.magicLink('aarav@example.in', 'link:aarav@example.in');
    expect(seen.headers()['Idempotency-Key']).toMatch(LEGAL_HEADER_VALUE);
  });
});
