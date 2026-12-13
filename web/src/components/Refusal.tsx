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

/**
 * A link to something that is not there: a draft rewritten or discarded, a
 * founder erased at their request (§9.6), an old or mistyped link. "Try
 * again" cannot help with that, and the problem's own detail names the row
 * by its UUID — true, and no use to the person reading it. So it says what
 * happened and where everything of that kind lives.
 */
const NOT_FOUND = 404;

const GONE: Record<string, { heading: string; body: string; to: '/' | '/review'; label: string }> = {
  draft: {
    heading: 'This draft no longer exists',
    body: 'It may have been rewritten or discarded, or the link is old. Every draft waiting on you is in Review.',
    to: '/review',
    label: 'Go to Review',
  },
  founder: {
    heading: 'This founder is not in InReach',
    body: 'They may have asked to be removed, or the link is old. Everyone InReach can write to is in People.',
    to: '/',
    label: 'Go to People',
  },
};

/** "Your list", "Your draft" — but a founder's page is not yours. */
function subject(noun: string): string {
  return noun === 'founder' ? 'This founder’s page' : `Your ${noun}`;
}

export function Refusal({
  error,
  noun,
}: {
  error: unknown;
  /** What did not load — "list", "queue", "outbox", "draft", "founder". */
  noun: string;
}): React.ReactNode {
  if (error instanceof ApiError && error.status === NOT_SIGNED_IN) {
    // Rarely seen: the shell swaps to the sign-in page as soon as any request
    // answers 401. This is what shows for the moment in between.
    return (
      <div className="empty">
        <h2>Your session has ended</h2>
        <p>Sign in again to carry on where you left off.</p>
        <button type="button" className="btn btn--primary" onClick={() => window.location.reload()}>
          Sign in again
        </button>
      </div>
    );
  }

  if (error instanceof ApiError && error.status === NO_PROFILE) {
    return (
      <div className="empty">
        <h2>Add your résumé first</h2>
        <p>
          InReach ranks every founder against your own experience, so there is nothing to show
          until it has read your résumé. It takes a minute.
        </p>
        <Link to="/intake" className="btn btn--primary">
          Add your résumé
        </Link>
      </div>
    );
  }

  const gone = GONE[noun];
  if (error instanceof ApiError && error.status === NOT_FOUND && gone) {
    return (
      <div className="empty">
        <h2>{gone.heading}</h2>
        <p>{gone.body}</p>
        <Link to={gone.to} className="btn btn--secondary">
          {gone.label}
        </Link>
      </div>
    );
  }

  const problem = error instanceof ApiError ? error : undefined;
  return (
    <div className="empty">
      <h2>{subject(noun)} could not be loaded</h2>
      <p>{problem ? problem.title : String((error as Error)?.message ?? error)}</p>
      {problem?.detail ? <p className="quiet">{problem.detail}</p> : null}
      {/* The trace id is the only thing connecting this screen to a line in a
          log, and a person reporting a fault can read it out. */}
      {problem?.traceId ? <p className="quiet">Reference {problem.traceId}</p> : null}
      <button type="button" className="btn btn--secondary" onClick={() => window.location.reload()}>
        Try again
      </button>
    </div>
  );
}
