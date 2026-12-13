/**
 * S0 — the way in. Sign in, then connect the mailbox the letters leave from.
 *
 * **This screen did not exist and the product could not be used.** Every
 * other screen assumes a session: S2 reads `/list`, S4 approves a draft, S5
 * watches the outbox. The session is minted by `GET /auth/callback`, and
 * nothing in the interface ever asked for a link — so the only way to sign in
 * was `tools/m4.py link` at a terminal. A deployment whose first screen is a
 * `401` is not a deployment.
 *
 * Three things it refuses to do, each because §11.2 says so:
 *
 * 1. **Say whether the address has an account.** `POST /auth/magic-link`
 *    answers the same `202` either way, deliberately: anything else is an
 *    enumeration oracle, and a screen that rendered "no such account" would
 *    reintroduce by copy what the route refuses by design. So the confirmation
 *    is about the *address*, not about the account.
 * 2. **Hold a token.** The session is `HttpOnly`; this screen never sees it.
 *    What it reads is `GET /me`, and "signed in" means that call answered.
 * 3. **Treat the development link as a feature.** When
 *    `AUTH_LINK_IN_RESPONSE` is set the link comes back in the response,
 *    which on a reachable deployment would let anybody sign in as anybody.
 *    It is rendered as the warning the API sends with it.
 * 4. **Say a link was emailed when it was not.** No deployment emails sign-in
 *    links yet (docs/23 P1.10), and the response's `delivery` says so. The
 *    confirmation follows it word for word: "check your inbox" for a mail
 *    nothing sent would be the product's first sentence, and false.
 *
 * The mailbox half is §11.7's: a grant lives server-side under `MAILBOX_KEY`,
 * so "connect" means *go to the provider*, and the only thing this screen
 * does with the answer is navigate to it.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { Pill } from '../../components/atoms';
import { useToast } from '../../components/Toast';
import { ApiError, api } from '../../lib/api/client';
import type { MagicLink, Mailbox } from '../../lib/api/schema';

/**
 * §11.7's mailbox states — the whole vocabulary, and only it.
 *
 * `ck_mailbox_status` in migration 0001 allows exactly three:
 * `connected | revoked | error`. Writing a fourth here would not be a
 * harmless extra key: a tone table with states the column cannot hold reads
 * like the column can hold them, and the next person adds a filter on one.
 */
const MAILBOX_TONE: Record<string, 'ok' | 'warn' | 'danger' | 'quiet'> = {
  connected: 'ok',
  revoked: 'danger',
  error: 'danger',
};

/** The providers §11.7 supports. Named here because the API takes a path segment. */
const PROVIDERS: readonly { id: string; label: string }[] = [
  { id: 'google', label: 'Gmail' },
  { id: 'microsoft', label: 'Outlook' },
];

function MailboxRow({
  box,
  onDisconnect,
  busy,
}: {
  box: Mailbox;
  onDisconnect: (id: string) => void;
  busy: boolean;
}): React.ReactNode {
  return (
    <li className="mailbox">
      <div className="grow">
        <strong>{box.address}</strong>
        <span className="quiet"> · {box.provider}</span>
        <div className="quiet">
          {/* The cap is the one number that decides whether today sends at
              all (§11.7), so it is on the row rather than behind a detail. */}
          {box.daily_cap} a day
          {box.warmup_day > 0 ? `, warm-up day ${box.warmup_day}` : null}
          {box.holds_grant ? null : ' · no grant stored'}
        </div>
      </div>
      <Pill tone={MAILBOX_TONE[box.status] ?? 'quiet'}>{box.status}</Pill>
      <button
        type="button"
        className="btn btn--secondary"
        disabled={busy}
        onClick={() => onDisconnect(box.mailbox_id)}
      >
        Disconnect
      </button>
    </li>
  );
}

interface Sent {
  expiresAt: string;
  delivery: MagicLink['delivery'];
  link?: string;
  warning?: string;
}

export function ConnectScreen(): React.ReactNode {
  const say = useToast();
  const client = useQueryClient();
  const [email, setEmail] = useState('');
  const [sent, setSent] = useState<Sent | null>(null);

  // `retry: false` because a 401 here is the answer, not a failure: it is how
  // this screen knows to show the sign-in form. Retrying it three times would
  // make the first paint slow for the signed-out person who is the whole
  // reason the screen exists.
  const me = useQuery({ queryKey: ['me'], queryFn: () => api.me(), retry: false });

  const link = useMutation({
    // The key is the address, so a double-click is one link and not two. A
    // second *deliberate* request after editing the field is a new key.
    mutationFn: (address: string) => api.magicLink(address, `link:${address}`),
    onSuccess: (result) => {
      const next: Sent = { expiresAt: result.expires_at, delivery: result.delivery };
      if (result.link !== undefined) next.link = result.link;
      if (result.warning !== undefined) next.warning = result.warning;
      setSent(next);
    },
    onError: (error) => say(error instanceof ApiError ? error.detail || error.title : String(error)),
  });

  const connect = useMutation({
    mutationFn: (provider: string) => api.connectMailbox(provider, `connect:${provider}`),
    onSuccess: (result) => {
      // Leaving the app is the point: the grant is the provider's to give.
      window.location.assign(result.url);
    },
    onError: (error) => say(error instanceof ApiError ? error.detail || error.title : String(error)),
  });

  const disconnect = useMutation({
    mutationFn: (id: string) => api.disconnectMailbox(id, `disconnect:${id}`),
    onSuccess: () => {
      say('Mailbox disconnected. Nothing will send from it.');
      void client.invalidateQueries({ queryKey: ['me'] });
    },
    onError: (error) => say(error instanceof ApiError ? error.detail || error.title : String(error)),
  });

  const signOut = useMutation({
    mutationFn: () => api.logout('logout'),
    onSuccess: () => {
      setSent(null);
      // **Reset, not invalidate.** A query that refetches into an error keeps
      // its last good `data`, so invalidating `['me']` left "Connected as …"
      // on screen after the session had ended — and every other cached
      // answer (the queue, the outbox, the profile) still in memory for the
      // next person to sign in on this tab. Resetting drops all of it and
      // refetches what is mounted, which now answers 401.
      void client.resetQueries();
    },
    onError: (error) => say(error instanceof ApiError ? error.detail || error.title : String(error)),
  });

  // ── signed out ────────────────────────────────────────────────────────
  if (me.isLoading) {
    return (
      <div className="empty">
        <h2>Checking your session</h2>
      </div>
    );
  }

  if (!me.data) {
    return (
      <div className="connect">
        <div className="connect__card">
          <h1>Sign in to InReach</h1>
          <p className="quiet">
            No password. You sign in with a link that works once and expires.
          </p>

          {sent ? (
            <div className="banner banner--ok" role="status">
              <div className="grow">
                <strong>A sign-in link was issued for {email}.</strong>
                <div className="quiet">
                  {sent.delivery === 'none'
                    ? 'This deployment does not email sign-in links yet, so nothing will arrive in your inbox; whoever runs it can give you yours. '
                    : ''}
                  It expires {new Date(sent.expiresAt).toLocaleString()}. We cannot say whether
                  this address already has an account — that is deliberate.
                </div>
                {sent.link ? (
                  <div className="banner banner--danger connect__dev">
                    <div className="grow">
                      <strong>Development setting.</strong>{' '}
                      {sent.warning ??
                        'AUTH_LINK_IN_RESPONSE is set, which lets any caller sign in as any address.'}
                      <div>
                        <a href={sent.link}>Use the link</a>
                      </div>
                    </div>
                  </div>
                ) : null}
              </div>
              <button
                type="button"
                className="btn btn--secondary"
                onClick={() => setSent(null)}
              >
                Use another address
              </button>
            </div>
          ) : (
            <form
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
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                placeholder="you@yourcompany.in"
              />
              <button type="submit" className="btn" disabled={link.isPending || !email.trim()}>
                {link.isPending ? 'Asking…' : 'Get a sign-in link'}
              </button>
            </form>
          )}
        </div>
      </div>
    );
  }

  // ── signed in ─────────────────────────────────────────────────────────
  const { email: who, mailboxes, quota_remaining: quota } = me.data;
  const sendable = mailboxes.filter((b) => b.status === 'connected');

  return (
    <div className="connect">
      <div className="connect__card">
        <h1>Connected as {who}</h1>
        <p className="quiet">
          {mailboxes.length === 0
            ? 'No mailbox yet. Nothing can send until one is connected.'
            : `${sendable.length} of ${mailboxes.length} can send. ` +
              `${quota['smtp_sends'] ?? 0} sends left in your own budget today.`}
        </p>

        {mailboxes.length === 0 ? (
          <div className="banner" role="status">
            <span className="grow">
              A letter leaves from your own address, not from ours — so the drafts you approve
              stay in the queue until a mailbox is connected.
            </span>
          </div>
        ) : (
          <ul className="mailboxes">
            {mailboxes.map((box) => (
              <MailboxRow
                key={box.mailbox_id}
                box={box}
                busy={disconnect.isPending}
                onDisconnect={(id) => disconnect.mutate(id)}
              />
            ))}
          </ul>
        )}

        <h2>Connect a mailbox</h2>
        <p className="quiet">
          You will be sent to the provider. The grant is stored encrypted on the server and never
          reaches this page.
        </p>
        <div className="chips">
          {PROVIDERS.map((provider) => (
            <button
              key={provider.id}
              type="button"
              className="btn btn--secondary"
              disabled={connect.isPending}
              onClick={() => connect.mutate(provider.id)}
            >
              {provider.label}
            </button>
          ))}
        </div>

        <hr />
        <button
          type="button"
          className="btn btn--secondary"
          disabled={signOut.isPending}
          onClick={() => signOut.mutate()}
        >
          Sign out
        </button>
      </div>
    </div>
  );
}
