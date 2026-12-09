/**
 * What a screen shows when the API refused it.
 *
 * **Written after signing in to the real product for the first time.** Two of
 * the three states below are not failures at all, and the app was presenting
 * both of them as one:
 *
 * - Signed out, the list said *"The list did not load — Sign in with a magic
 *   link (§11.2)."* That is the 401's `detail`, which is written for whoever
 *   is reading a problem document, and it was the first sentence the product
 *   ever said to a new user. It names a specification section and no button.
 * - Signed in with no profile, it said *"The list did not load — POST
 *   /profile with résumé text first (§5.1)."* The list had loaded. The route
 *   answered `409` precisely because it knows what is missing, and the screen
 *   turned that into an HTTP verb the person cannot type.
 *
 * Meanwhile S4 two routes away was already doing this properly — *"Queue
 * clear. Nothing is waiting on you…"* with a link to the next thing. So this
 * is not a new standard, it is the product's own standard applied to the four
 * screens that had each written their own.
 *
 * The rule: **a refusal that names the next step renders as that step.**
 * Everything else renders as the error it is, unchanged — including the
 * trace id, because the one thing this must not do is make a real fault look
 * like a tidy empty state.
 */

import { Link } from '@tanstack/react-router';

import { ApiError } from '../lib/api/client';

/**
 * `GET /list` answers 409 when the account has no profile yet: the list
 * cannot be scored against nothing. It is the onboarding state, not a
 * conflict anyone needs to resolve.
 */
const NO_PROFILE = 409;

const NOT_SIGNED_IN = 401;

export function Refusal({
  error,
  noun,
}: {
  error: unknown;
  /** What did not load — "list", "queue", "outbox", "draft". */
  noun: string;
}): React.ReactNode {
  if (error instanceof ApiError && error.status === NOT_SIGNED_IN) {
    return (
      <div className="empty">
        <h2>Sign in to carry on</h2>
        <p>
          InReach writes as you, from your own mailbox, so it needs to know who you are before
          it shows you anyone.
        </p>
        <p>
          <Link to="/connect">Sign in with a magic link</Link>
        </p>
      </div>
    );
  }

  if (error instanceof ApiError && error.status === NO_PROFILE) {
    return (
      <div className="empty">
        <h2>Your résumé first</h2>
        <p>
          Every candidate is ranked against <em>you</em> — a shared employer, a shared
          institution, an artefact in common. Until the ranking has something to compare
          against, there is nothing honest to put in this list.
        </p>
        <p>
          <Link to="/intake">Paste your résumé</Link>
        </p>
      </div>
    );
  }

  const problem = error instanceof ApiError ? error : undefined;
  return (
    <div className="empty">
      <h2>The {noun} did not load</h2>
      <p>{problem ? problem.title : String((error as Error)?.message ?? error)}</p>
      {problem?.detail ? <p className="quiet">{problem.detail}</p> : null}
      {/* The trace id is the only thing connecting this screen to a line in a
          log, and a person reporting a fault can read it out. */}
      {problem?.traceId ? <p className="quiet">Trace {problem.traceId}</p> : null}
    </div>
  );
}
