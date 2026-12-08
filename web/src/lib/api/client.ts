/**
 * One fetch wrapper, with the four things every call in this app needs.
 *
 * 1. **Cookies.** §4.2's session is a `HttpOnly` cookie, so every request is
 *    `credentials: 'include'` and nothing in the frontend ever holds a token.
 * 2. **RFC 9457.** A refusal is a problem document, not a string. `ApiError`
 *    carries `title` and `detail` because those are the two sentences the
 *    backend wrote for a person to read — and §5.0's whole argument is that a
 *    409 from `/draft/{id}/approve` is a *prompt*, not an error.
 * 3. **Idempotency.** Appendix C's cross-cutting rule: every mutating route
 *    takes an `Idempotency-Key`. It is minted here so no caller can forget,
 *    and it is stable per logical action via the `key` argument — a retry of
 *    the same approve must carry the same key or it is not a retry.
 * 4. **Shape drift.** `expect()` asserts the keys the screens read, and it
 *    takes them from `contract.json` rather than from literals here —
 *    `api/tests/test_m7_contract.py` drives every route in that file against
 *    the real application and asserts the live response carries them. One
 *    file, read from both sides, is the only reason the hand-written types in
 *    `schema.ts` are defensible rather than merely explained. See that file's
 *    header for why they are hand-written at all.
 */

import CONTRACT from './contract.json';
import type {
  ApproveResponse,
  Draft,
  Me,
  ListResponse,
  OutboxResponse,
  Problem,
  QueueResponse,
  Tier,
} from './schema';

/** Same-origin by default; the dev server proxies nothing, so this is set. */
const BASE = (import.meta.env?.VITE_API_BASE as string | undefined) ?? 'http://localhost:8000';

export class ApiError extends Error {
  readonly status: number;
  readonly title: string;
  readonly detail: string;
  readonly traceId: string | undefined;

  constructor(status: number, problem: Partial<Problem>) {
    super(problem.detail ?? problem.title ?? `HTTP ${status}`);
    this.name = 'ApiError';
    this.status = status;
    this.title = problem.title ?? `HTTP ${status}`;
    this.detail = problem.detail ?? '';
    this.traceId = problem.trace_id;
  }
}

/**
 * Asserts the response carries the keys the caller reads.
 *
 * Throws rather than returning a default. A screen rendering "0 strong
 * matches" because the key was renamed to `tier_counts` is worse than a
 * screen saying which key went missing: the first looks like an answer.
 */
type Route = keyof typeof CONTRACT.routes;

function expect<T>(route: Route, path: string, body: unknown): T {
  const keys: readonly string[] = CONTRACT.routes[route];
  if (body === null || typeof body !== 'object') {
    throw new ApiError(500, {
      title: 'Unreadable response',
      detail: `${path} did not return a JSON object.`,
    });
  }
  const missing = keys.filter((k) => !(k in (body as Record<string, unknown>)));
  if (missing.length > 0) {
    throw new ApiError(500, {
      title: 'The API changed shape',
      detail:
        `${path} is missing ${missing.map((m) => `\`${m}\``).join(', ')}. ` +
        'The frontend types in src/lib/api/schema.ts are hand-written — see ' +
        'that file for why — so this is the drift they warn about.',
    });
  }
  return body as T;
}

type Method = 'GET' | 'POST' | 'PATCH' | 'DELETE';

async function call(
  method: Method,
  path: string,
  options: { body?: unknown; key?: string } = {},
): Promise<unknown> {
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (options.body !== undefined) headers['Content-Type'] = 'application/json';
  if (method !== 'GET') {
    // Stable per logical action when the caller supplies one, random when it
    // does not. `crypto.randomUUID` is the only randomness in this file.
    headers['Idempotency-Key'] = options.key ?? crypto.randomUUID();
  }
  const response = await fetch(`${BASE}${path}`, {
    method,
    headers,
    credentials: 'include',
    ...(options.body !== undefined ? { body: JSON.stringify(options.body) } : {}),
  });
  const text = await response.text();
  const parsed: unknown = text ? JSON.parse(text) : null;
  if (!response.ok) {
    throw new ApiError(response.status, (parsed ?? {}) as Partial<Problem>);
  }
  return parsed;
}

export interface ListQuery {
  tier?: Tier | undefined;
  q?: string | undefined;
  sector?: string | undefined;
  city?: string | undefined;
  hiring?: boolean | undefined;
  limit?: number | undefined;
  offset?: number | undefined;
}

function query(params: ListQuery): string {
  const search = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === '' || v === false) continue;
    search.set(k, String(v));
  }
  const s = search.toString();
  return s ? `?${s}` : '';
}

export const api = {
  async list(params: ListQuery = {}): Promise<ListResponse> {
    const path = `/list${query(params)}`;
    return expect<ListResponse>('GET /list', `GET ${path}`, await call('GET', path));
  },

  async me(): Promise<Me> {
    return expect<Me>('GET /me', 'GET /me', await call('GET', '/me'));
  },

  async queue(state?: string): Promise<QueueResponse> {
    const path = `/queue${state ? `?state=${encodeURIComponent(state)}` : ''}`;
    return expect<QueueResponse>('GET /queue', `GET ${path}`, await call('GET', path));
  },

  async draft(draftId: string): Promise<Draft> {
    const path = `/draft/${encodeURIComponent(draftId)}`;
    return expect<Draft>('GET /draft/{id}', `GET ${path}`, await call('GET', path));
  },

  async outbox(state?: string): Promise<OutboxResponse> {
    const path = `/outbox${state ? `?state=${encodeURIComponent(state)}` : ''}`;
    return expect<OutboxResponse>('GET /outbox', `GET ${path}`, await call('GET', path));
  },

  /** §5.0's prompt lives in the 409 this can throw; S4 renders it as one. */
  async approve(draftId: string, key: string): Promise<ApproveResponse> {
    const path = `/draft/${encodeURIComponent(draftId)}/approve`;
    return expect<ApproveResponse>(
      'POST /draft/{id}/approve',
      `POST ${path}`,
      await call('POST', path, { key }),
    );
  },

  async hold(draftId: string, reason: string, key: string): Promise<unknown> {
    return call('POST', `/draft/${encodeURIComponent(draftId)}/hold`, {
      body: { reason },
      key,
    });
  },

  async regenerate(
    draftId: string,
    options: { ordinal?: number; note?: string },
    key: string,
  ): Promise<unknown> {
    return call('POST', `/draft/${encodeURIComponent(draftId)}/regenerate`, {
      body: options,
      key,
    });
  },

  /**
   * `person_ids` is not optional decoration: without it the route picks its
   * own top candidates, so a `d` pressed on one row would queue *a* draft
   * rather than *that person's* — and the toast would name the wrong person.
   */
  async fill(
    options: { count?: number; person_ids?: string[] },
    key: string,
  ): Promise<unknown> {
    return call('POST', '/queue/fill', { body: options, key });
  },

  /** §7.10's human verdict. The only way an `uncertain` row ever leaves. */
  async adjudicate(
    outboxId: string,
    verdict: 'delivered' | 'not_delivered',
    note: string | null,
    key: string,
  ): Promise<unknown> {
    return call('POST', `/outbox/${encodeURIComponent(outboxId)}/adjudicate`, {
      body: { verdict, note },
      key,
    });
  },
};
