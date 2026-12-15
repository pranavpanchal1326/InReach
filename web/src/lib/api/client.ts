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
 * 3b. **CSRF.** The session is a cookie, so the browser attaches it to a
 *    cross-site form post too. §11.2's double-submit check is the answer:
 *    sign-in sets a second, *readable* cookie, and every mutation echoes its
 *    value in `X-CSRF-Token`. Done here for the same reason as the
 *    idempotency key — one place, so no screen can forget it and discover the
 *    `403` in production.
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
  Correction,
  DocumentText,
  Draft,
  EditedDraft,
  IntakeResult,
  MagicLink,
  MailboxConsent,
  Me,
  ListResponse,
  OutboxResponse,
  PersonResponse,
  Problem,
  ProfileResponse,
  QueueResponse,
  Rescore,
  SettingsPatch,
  ThreadsResponse,
  Tier,
  Withdrawn,
} from './schema';

/** Same-origin by default; the dev server proxies nothing, so this is set. */
const BASE = (import.meta.env?.VITE_API_BASE as string | undefined) ?? 'http://localhost:8000';

/** §11.2's header name. The backend's constant is `perimeter.CSRF_HEADER`. */
const CSRF_HEADER = 'X-CSRF-Token';

/**
 * The CSRF cookie's value, or `''`.
 *
 * **Found by suffix, not by name.** The backend derives the cookie from
 * `SESSION_COOKIE` — `margin_session_csrf` by default — precisely so that two
 * deployments sharing a domain cannot hand each other a token that will not
 * match (`perimeter.csrf_cookie_name`). A literal here would be a third place
 * that has to be changed when an environment renames its session cookie, and
 * the failure would be a 403 at the first approve rather than a build error.
 *
 * `document.cookie` holds only the non-`HttpOnly` cookies, which is why this
 * can see the CSRF one and can never see the session itself.
 */
export function csrfToken(): string {
  if (typeof document === 'undefined') return '';
  for (const part of document.cookie.split(';')) {
    const eq = part.indexOf('=');
    if (eq < 0) continue;
    const name = part.slice(0, eq).trim();
    if (name.endsWith('_csrf')) return decodeURIComponent(part.slice(eq + 1).trim());
  }
  return '';
}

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

/**
 * The longest `Idempotency-Key` this client will put on the wire.
 *
 * Not a protocol limit — there is none — but a header is a shared budget and
 * `correct:${JSON.stringify(corrections)}` has no upper bound at all.
 */
const KEY_MAX = 96;

/** Everything outside RFC 9110's token grammar that we are willing to keep. */
const KEY_UNSAFE = /[^A-Za-z0-9._:-]/g;

/**
 * 64-bit FNV-1a over the UTF-8 bytes, as hex.
 *
 * `BigInt` rather than two 32-bit halves because the halves are where this
 * gets written wrong, and this runs once per mutation — not in a loop that
 * anyone will profile.
 */
function fnv1a64(value: string): string {
  const PRIME = 0x100000001b3n;
  const MASK = 0xffffffffffffffffn;
  let hash = 0xcbf29ce484222325n;
  for (const byte of new TextEncoder().encode(value)) {
    hash = ((hash ^ BigInt(byte)) * PRIME) & MASK;
  }
  return hash.toString(16).padStart(16, '0');
}

/**
 * A logical action key, as a value a browser will actually send.
 *
 * **This is a real bug's fix, not a precaution.** S1 derived its key from the
 * résumé — `intake:${text.length}:${text.slice(0, 64)}` — so that a double
 * submit is one intake. A résumé's first 64 characters contain a newline, and
 * a newline is not a legal header value: `fetch` threw
 * `TypeError: Failed to execute 'fetch' on 'Window': Invalid value` before
 * the request left the browser, and **every** résumé upload failed. Both
 * suites were green, because jsdom's `fetch` does not enforce the grammar a
 * browser enforces.  `PATCH /profile` and `PATCH /me/settings` build their
 * keys out of `JSON.stringify` and were one non-Latin-1 character from the
 * same failure.
 *
 * So the sanitising happens **here**, beside the minting, for the reason the
 * minting is here: a screen cannot forget it, and a screen cannot reintroduce
 * it by composing a key out of something a person typed.
 *
 * The hash of the *whole* key is what keeps it an idempotency key — two
 * different résumés must not collapse into one retry once the unsafe
 * characters are replaced. The readable prefix is kept so the value still
 * says which action it belongs to in a log.
 */
export function headerSafeKey(key: string): string {
  const digest = fnv1a64(key);
  const prefix = key.replace(KEY_UNSAFE, '-').slice(0, KEY_MAX - digest.length - 1);
  return `${prefix}.${digest}`;
}

/**
 * The browser's IANA zone, or nothing. A guess about a default, so a runtime
 * that cannot say is not a reason for sign-in to fail; the API also drops a
 * zone it cannot resolve, and the account then starts in UTC.
 */
function browserZone(): string | undefined {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || undefined;
  } catch {
    return undefined;
  }
}

async function call(
  method: Method,
  path: string,
  options: { body?: unknown; key?: string; raw?: Blob } = {},
): Promise<unknown> {
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (options.body !== undefined) headers['Content-Type'] = 'application/json';
  // A file sent as itself. The browser's guess at its type goes along, and
  // the API ignores it and reads the bytes — see `POST /profile/document`.
  if (options.raw !== undefined) {
    headers['Content-Type'] = options.raw.type || 'application/octet-stream';
  }
  if (method !== 'GET') {
    // Stable per logical action when the caller supplies one, random when it
    // does not. `crypto.randomUUID` is the only randomness in this file.
    headers['Idempotency-Key'] = options.key
      ? headerSafeKey(options.key)
      : crypto.randomUUID();
    // The other half of §11.2's double submit. Omitted when there is no
    // cookie to read — an unauthenticated mutation is going to be refused for
    // that reason, and sending an empty header would make it look like a CSRF
    // failure instead, which is the wrong sentence to put in front of a
    // person who is simply signed out.
    const csrf = csrfToken();
    if (csrf) headers[CSRF_HEADER] = csrf;
  }
  let response: Response;
  try {
    response = await fetch(`${BASE}${path}`, {
      method,
      headers,
      credentials: 'include',
      ...(options.body !== undefined ? { body: JSON.stringify(options.body) } : {}),
      ...(options.raw !== undefined ? { body: options.raw } : {}),
    });
  } catch {
    // `fetch` rejects only when no response arrived at all: the API is down,
    // the network is gone, or CORS refused the response. The browser's own
    // sentence for all three is "Failed to fetch", which names nothing a
    // person can act on, so it is replaced by one that does.
    throw new ApiError(UNREACHABLE, {
      title: 'Cannot reach InReach',
      detail: `Nothing answered at ${BASE}. Check that the API is running, then try again.`,
    });
  }
  const text = await response.text();
  let parsed: unknown = null;
  if (text) {
    try {
      parsed = JSON.parse(text);
    } catch {
      // A proxy's 502 page, or a platform's HTML error, is not a problem
      // document. Parsing it would throw a `SyntaxError` about `<` and that
      // would be the sentence on screen; the status line is the honest part.
      if (response.ok) {
        throw new ApiError(response.status, {
          title: 'Unreadable response',
          detail: `${method} ${path} did not return JSON.`,
        });
      }
    }
  }
  if (!response.ok) {
    const problem = parsed !== null && typeof parsed === 'object' ? parsed : {};
    throw new ApiError(response.status, {
      title: response.statusText || `HTTP ${response.status}`,
      ...(problem as Partial<Problem>),
    });
  }
  return parsed;
}

/** `ApiError.status` when no response arrived at all. */
export const UNREACHABLE = 0;

/**
 * React Query's retry policy for every query in the app.
 *
 * A `4xx` is an answer, not a fault: a 401 retried is still signed out, a 409
 * retried is still missing a profile, and each retry doubles the requests a
 * signed-out first paint makes. Only what might succeed a moment later is
 * retried, once: the network and the server's own failures.
 */
export function shouldRetry(failures: number, error: unknown): boolean {
  if (failures >= 1) return false;
  if (error instanceof ApiError && error.status >= 400 && error.status < 500) return false;
  return true;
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

  /**
   * S0's first call. Answers `202` with the same body for an address that has
   * an account and one that does not, so the screen says "check your inbox"
   * either way — see `MagicLink`.
   *
   * It carries the browser's timezone, which the link takes to the account it
   * creates; without it every account began in UTC and a send window was hours
   * from the one the person set. An existing account keeps its own zone.
   */
  async magicLink(email: string, key: string): Promise<MagicLink> {
    const timezone = browserZone();
    return expect<MagicLink>(
      'POST /auth/magic-link',
      'POST /auth/magic-link',
      await call('POST', '/auth/magic-link', {
        body: timezone ? { email, timezone } : { email },
        key,
      }),
    );
  },

  /**
   * §11.6's settings. Every field optional — **absent means unchanged**, so
   * S8 sends only what the person edited rather than echoing the whole
   * object back. Echoing it would turn a stale read into a silent overwrite
   * of a value changed on another device.
   */
  async saveSettings(patch: SettingsPatch, key: string): Promise<unknown> {
    return call('PATCH', '/me/settings', { body: patch, key });
  },

  /** §5.1's profile, or `{ profile: null }` before the first intake. */
  async profile(): Promise<ProfileResponse> {
    return (await call('GET', '/profile')) as ProfileResponse;
  },

  /**
   * A PDF or Word résumé, as text. Nothing is stored and nothing changes, so
   * the text comes back for the person to check and then goes to `intake`
   * like anything typed — which is what keeps every extracted span pointing
   * at words they have seen.
   */
  async document(file: Blob): Promise<DocumentText> {
    return expect<DocumentText>(
      'POST /profile/document',
      'POST /profile/document',
      await call('POST', '/profile/document', { raw: file }),
    );
  },

  /**
   * §5.1's intake. Takes résumé **text**, not a file — see
   * `margin/profile/routes.py` on why — and answers with what it read.
   *
   * The key is derived from the text so that a double-submit is one intake:
   * every upload writes version *n+1* and restales drafts, so two of them is
   * a visible, wrong event rather than a wasted request.
   */
  async intake(
    resumeText: string,
    samples: string[],
    key: string,
  ): Promise<IntakeResult> {
    return (await call('POST', '/profile', {
      body: { resume_text: resumeText, samples },
      key,
    })) as IntakeResult;
  },

  /**
   * Runs the `score` sweep again for the current profile, for when the last
   * one found nobody. The corpus grows on its own, so a sweep that ran before
   * the companies were read is incomplete, not wrong. The API dedupes within
   * the minute, so a second click queues nothing.
   */
  async rescore(key: string): Promise<Rescore> {
    return expect<Rescore>(
      'POST /profile/rescore',
      'POST /profile/rescore',
      await call('POST', '/profile/rescore', { key }),
    );
  },

  /** §5.1's corrections. A correction bumps `profile.version`. */
  async correctProfile(corrections: Correction[], key: string): Promise<unknown> {
    return call('PATCH', '/profile', { body: { corrections }, key });
  },

  /** Ends this session only. The other devices' sessions are §11.2's concern. */
  async logout(key: string): Promise<unknown> {
    return call('POST', '/auth/logout', { key });
  },

  /**
   * Begins the provider's consent flow and returns where to send the person.
   * The client never holds the grant: the provider redirects to
   * `/mailbox/callback/{provider}` and the API stores it under `MAILBOX_KEY`.
   */
  async connectMailbox(provider: string, key: string): Promise<MailboxConsent> {
    const path = `/mailbox/connect/${encodeURIComponent(provider)}`;
    return (await call('POST', path, { key })) as MailboxConsent;
  },

  /** Revokes one mailbox. §11.7's caps are per mailbox, so this is not cosmetic. */
  async disconnectMailbox(mailboxId: string, key: string): Promise<unknown> {
    return call('DELETE', `/mailbox/${encodeURIComponent(mailboxId)}`, { key });
  },

  async queue(state?: string): Promise<QueueResponse> {
    const path = `/queue${state ? `?state=${encodeURIComponent(state)}` : ''}`;
    return expect<QueueResponse>('GET /queue', `GET ${path}`, await call('GET', path));
  },

  async draft(draftId: string): Promise<Draft> {
    const path = `/draft/${encodeURIComponent(draftId)}`;
    return expect<Draft>('GET /draft/{id}', `GET ${path}`, await call('GET', path));
  },

  /**
   * Rewrite one sentence. The server keeps a citation only where its words are
   * still in the sentence and re-runs every gate; the answer is the draft as
   * it now stands, plus what happened to the sentence's citations.
   */
  async editSentence(draftId: string, ordinal: number, text: string): Promise<EditedDraft> {
    const path = `/draft/${encodeURIComponent(draftId)}/sentences/${ordinal}`;
    return expect<EditedDraft>(
      'PATCH /draft/{id}/sentences/{n}',
      `PATCH ${path}`,
      await call('PATCH', path, { body: { text } }),
    );
  },

  /** S3: the person, both timelines, the overlap, and why they are in the list. */
  async person(personId: string): Promise<PersonResponse> {
    const path = `/person/${encodeURIComponent(personId)}`;
    return expect<PersonResponse>('GET /person/{id}', `GET ${path}`, await call('GET', path));
  },

  async outbox(state?: string): Promise<OutboxResponse> {
    const path = `/outbox${state ? `?state=${encodeURIComponent(state)}` : ''}`;
    return expect<OutboxResponse>('GET /outbox', `GET ${path}`, await call('GET', path));
  },

  /** S5's replies: one row per conversation, and the reply rate with its caveat. */
  async threads(state?: string): Promise<ThreadsResponse> {
    const path = `/threads${state ? `?state=${encodeURIComponent(state)}` : ''}`;
    return expect<ThreadsResponse>('GET /threads', `GET ${path}`, await call('GET', path));
  },

  /**
   * Take an approval back while its letter is still queued. 409 once a tick
   * has picked it up. The key is the row: withdrawing twice is one decision.
   */
  async withdraw(outboxId: string): Promise<Withdrawn> {
    return (await call('POST', `/outbox/${encodeURIComponent(outboxId)}/withdraw`, {
      key: `withdraw:${outboxId}`,
    })) as Withdrawn;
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
