/**
 * S0 — the mailbox the letters leave from.
 *
 * Signing in used to happen here too; it is now `components/SignIn.tsx`,
 * which the shell shows on every route until there is a session. What
 * follows is kept as the record of why the sign-in works the way it does.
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
import { Pill } from '../../components/atoms';
import { useToast } from '../../components/Toast';
import { ApiError, api } from '../../lib/api/client';
import type { Mailbox } from '../../lib/api/schema';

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

/**
 * The providers the API can connect, by the path segment it takes.
 *
 * This said `google` and `microsoft`. The API's `mailbox.PROVIDERS` is
 * `gmail` and nothing else, so the Gmail button answered "No such provider"
 * every time and Outlook offered a connection that does not exist.
 */
const PROVIDERS: readonly { id: string; label: string }[] = [{ id: 'gmail', label: 'Connect Gmail' }];

/** What a refused connection means, in words a person can act on. */
function connectError(error: Error): string {
  if (error instanceof ApiError) {
    if (error.status === 503) {
      return 'Gmail sign-in is not set up on this server yet. Whoever runs InReach needs to add its Google OAuth client.';
    }
    return error.detail || error.title;
  }
  return 'InReach could not be reached. Check your connection and try again.';
}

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
          Up to {box.daily_cap} a day
          {box.warmup_day > 0 ? `, warm-up day ${box.warmup_day}` : null}
          {box.holds_grant ? null : ' · needs reconnecting'}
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

export function ConnectScreen(): React.ReactNode {
  const say = useToast();
  const client = useQueryClient();

  // The shell has already asked; this reads the same cached answer.
  const me = useQuery({ queryKey: ['me'], queryFn: () => api.me(), retry: false });

  const connect = useMutation({
    mutationFn: (provider: string) => api.connectMailbox(provider, `connect:${provider}`),
    onSuccess: (result) => {
      // Leaving the app is the point: the grant is the provider's to give.
      window.location.assign(result.url);
    },
    onError: (error) => say(connectError(error)),
  });

  const disconnect = useMutation({
    mutationFn: (id: string) => api.disconnectMailbox(id, `disconnect:${id}`),
    onSuccess: () => {
      say('Mailbox disconnected. Nothing will send from it.');
      void client.invalidateQueries({ queryKey: ['me'] });
    },
    onError: (error) => say(error instanceof ApiError ? error.detail || error.title : String(error)),
  });

  if (!me.data) {
    return (
      <div className="empty">
        <h2>Loading your mailbox</h2>
      </div>
    );
  }

  const { email: who, mailboxes, quota_remaining: quota } = me.data;
  const sendable = mailboxes.filter((b) => b.status === 'connected');

  return (
    <div className="connect">
      <div className="connect__card">
        <h1>Your mailbox</h1>
        <p className="quiet">
          {mailboxes.length === 0
            ? `Signed in as ${who}. Connect the mailbox your letters should come from.`
            : `${sendable.length} of ${mailboxes.length} connected and able to send. ` +
              `${quota['smtp_sends'] ?? 0} sends left today.`}
        </p>

        {mailboxes.length === 0 ? (
          <div className="banner" role="status">
            <span className="grow">
              Letters leave from your own address, never from ours. Until a mailbox is connected,
              the letters you approve wait in the queue and nothing is sent.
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

        <h2>{mailboxes.length === 0 ? 'Connect a mailbox' : 'Connect another'}</h2>
        <p className="quiet">
          You will be taken to Google to allow sending. The permission is stored encrypted on the
          server, and you can disconnect at any time.
        </p>
        <div className="chips">
          {PROVIDERS.map((provider) => (
            <button
              key={provider.id}
              type="button"
              className="btn btn--primary"
              disabled={connect.isPending}
              onClick={() => connect.mutate(provider.id)}
            >
              {connect.isPending ? 'Opening Google…' : provider.label}
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
