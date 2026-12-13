/**
 * The way in, as a page of its own.
 *
 * It used to render inside the shell, so a visitor who was not signed in saw
 * the whole workspace — a sidebar of dashes, a "Today's room" meter, a status
 * bar of key bindings — around a form that was the only thing on screen that
 * worked. Now the shell shows this instead, on every route, until `GET /me`
 * answers; the URL is kept, so the link a person followed is where they land.
 *
 * What it still refuses to do (§11.2), unchanged from S0:
 *
 * 1. **Say whether the address has an account.** The route answers `202`
 *    either way, and the confirmation is about the address, not the account.
 * 2. **Say a link was emailed when it was not.** No deployment emails sign-in
 *    links yet, and `delivery` says so; the copy follows it.
 * 3. **Pass the development link off as normal.** When the API hands the link
 *    back (`AUTH_LINK_IN_RESPONSE`), it is shown inside a note that says what
 *    that setting is.
 */

import { useMutation } from '@tanstack/react-query';
import { useRouter, useRouterState } from '@tanstack/react-router';
import { useEffect, useState } from 'react';
import { ApiError, api } from '../lib/api/client';
import type { MagicLink } from '../lib/api/schema';
import { siteHref } from '../lib/links';
import { useToast } from './Toast';

interface Sent {
  email: string;
  expiresAt: string;
  delivery: MagicLink['delivery'];
  link?: string;
  warning?: string;
}

/** "15 minutes", from the link's expiry, for a sentence rather than a timestamp. */
function lifetime(expiresAt: string): string {
  const minutes = Math.round((new Date(expiresAt).getTime() - Date.now()) / 60_000);
  if (!Number.isFinite(minutes) || minutes <= 1) return 'a few minutes';
  if (minutes < 120) return `${minutes} minutes`;
  return `${Math.round(minutes / 60)} hours`;
}

/** The site's mark: a line that rises to a point, the letter reaching its reader. */
export function Mark(): React.ReactNode {
  return (
    <svg width="14" height="10" viewBox="0 0 30 18" fill="none" aria-hidden="true">
      <path
        d="M2 14h13.5c3.4 0 4.6-8.6 8.4-8.6"
        stroke="currentColor"
        strokeWidth="2.6"
        strokeLinecap="round"
      />
      <circle cx="25.2" cy="5.2" r="3.4" fill="currentColor" />
    </svg>
  );
}

export function SignIn(): React.ReactNode {
  const say = useToast();
  const [email, setEmail] = useState('');
  const [sent, setSent] = useState<Sent | null>(null);

  // `?link=invalid` is where `GET /auth/callback` sends a browser whose link
  // it refused — expired, spent or never issued, deliberately alike. Read once
  // from the raw search (the list route's `validateSearch` keeps only its own
  // filters), then taken out of the address so a reload or a bookmark does
  // not keep saying it; the notice stays until a new link answers it.
  const router = useRouter();
  const location = useRouterState({ select: (state) => state.location });
  const [refused, setRefused] = useState(
    () => (location.search as Record<string, unknown>)['link'] === 'invalid',
  );
  useEffect(() => {
    if (!refused) return;
    const rest = new URLSearchParams(location.searchStr);
    if (!rest.has('link')) return;
    rest.delete('link');
    const query = rest.toString();
    router.history.replace(
      `${location.pathname}${query ? `?${query}` : ''}${location.hash ? `#${location.hash}` : ''}`,
    );
  }, [refused, location, router]);

  // Shown on every route until `GET /me` answers, so the window says sign-in
  // rather than the name of a screen the visitor cannot see (WCAG 2.4.2).
  useEffect(() => {
    document.title = 'Sign in · InReach';
  }, []);

  const link = useMutation({
    // The key is the address, so a double-click is one link and not two. A
    // second *deliberate* request after editing the field is a new key.
    mutationFn: (address: string) => api.magicLink(address, `link:${address}`),
    onSuccess: (result, address) => {
      const next: Sent = { email: address, expiresAt: result.expires_at, delivery: result.delivery };
      if (result.link !== undefined) next.link = result.link;
      if (result.warning !== undefined) next.warning = result.warning;
      setSent(next);
      setRefused(false);
    },
    onError: (error) =>
      say(
        error instanceof ApiError
          ? error.status === 429
            ? 'Too many requests for a link. Wait a minute and try again.'
            : error.detail || error.title
          : 'InReach could not be reached. Check your connection and try again.',
      ),
  });

  const home = siteHref('/');
  const privacy = siteHref('/privacy/');
  const terms = siteHref('/terms/');

  const brand = (
    <>
      <span className="glyph">
        <Mark />
      </span>
      <b>InReach</b>
    </>
  );

  return (
    <div className="auth">
      <header className="auth__top">
        {home ? (
          <a className="auth__brand" href={home} aria-label="InReach, home">
            {brand}
          </a>
        ) : (
          <span className="auth__brand">{brand}</span>
        )}
      </header>

      <main className="auth__main" id="main">
        <section className="auth__card glass" aria-labelledby="auth-title">
          {sent ? (
            <div className="auth__sent" role="status">
              <h1 id="auth-title">
                {sent.delivery === 'none' ? 'Your link is ready' : 'Your sign-in link'}
              </h1>
              <p className="auth__lede">
                <span>A sign-in link was issued for {sent.email}.</span> It works once and
                expires in {lifetime(sent.expiresAt)}.
              </p>
              {sent.delivery === 'none' ? (
                <p className="quiet">
                  This server does not email sign-in links yet, so nothing will arrive in your
                  inbox. Whoever runs InReach for you can send you the link.
                </p>
              ) : null}

              {sent.link ? (
                <div className="auth__dev">
                  <p>
                    <strong>Development mode.</strong>{' '}
                    {sent.warning ??
                      'The link is shown here instead of being emailed. Never run a public server this way.'}
                  </p>
                  <a className="btn btn--primary btn--lg btn--block" href={sent.link}>
                    Continue to InReach
                  </a>
                </div>
              ) : null}

              <button
                type="button"
                className="btn btn--ghost auth__again"
                onClick={() => setSent(null)}
              >
                Use a different email
              </button>
            </div>
          ) : (
            <>
              <h1 id="auth-title">Sign in to InReach</h1>
              {refused ? (
                // Not *why*: the server tells nobody which of the three it was.
                <p className="auth__notice" role="alert">
                  That sign-in link cannot be used. Each link works once, and only for a short
                  while. Ask for a new one below.
                </p>
              ) : null}
              <p className="auth__lede">
                Enter your email and we will give you a sign-in link. There is no password to
                remember.
              </p>
              <form
                className="auth__form"
                aria-label="Sign in"
                onSubmit={(event) => {
                  event.preventDefault();
                  const address = email.trim();
                  if (address) link.mutate(address);
                }}
              >
                <label htmlFor="connect-email">Your email address</label>
                <input
                  id="connect-email"
                  type="email"
                  required
                  autoComplete="email"
                  inputMode="email"
                  spellCheck={false}
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                  placeholder="you@example.com"
                />
                <button
                  type="submit"
                  className="btn btn--primary btn--lg btn--block"
                  disabled={link.isPending || !email.trim()}
                >
                  {link.isPending ? 'Sending…' : 'Get a sign-in link'}
                </button>
              </form>
              <p className="auth__fine">
                New here? The same link creates your account. Nothing is sent to anyone until you
                approve it.
              </p>
            </>
          )}
        </section>
      </main>

      {privacy || terms || home ? (
        <footer className="auth__foot">
          {privacy ? <a href={privacy}>Privacy</a> : null}
          {terms ? <a href={terms}>Terms</a> : null}
          {home ? <a href={home}>About InReach</a> : null}
        </footer>
      ) : null}
    </div>
  );
}
