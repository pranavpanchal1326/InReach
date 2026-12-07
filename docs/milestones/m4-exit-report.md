# M4 — Account layer: exit report

> M4 Account layer — sign-in, mailbox connect, **revoke verified at Google**,
> per-user quota · RLS asserted by running every query as a second user and
> expecting zero rows
>
> — BLUEPRINT.md §10.2

**Verdict: the layer is built, the RLS criterion passes table by table, and
three of the four other criteria pass. "Revoke verified at Google" is verified
against a stub and has never touched Google**, because §0.4 forbids holding a
real grant and nothing in this repository ever has. That cell stays open, and
saying so is the point of this report.

173 tests across six files. The one that is the exit criterion is
`tests/test_m4_rls.py`, which parametrises over the migration's own table list
and asserts, for all 16 per-user tables, that the owner reaches her row and a
second user counts zero.

Three things up front.

1. **Identity is built here, not at Supabase Auth, and that is a divergence
   from §11.2.** ADR-0005 records why: the test suite runs against a local
   Postgres and cannot reach a hosted `auth.users`; §11.1's policies compare
   against a `user_id` that therefore has to be ours; and a JWT cannot be
   revoked, which §11.11's `DELETE /me` and §11.8's "this session ended at
   14:02" both require. §11.2's *policy* — magic link only, no password —
   is kept in full.
2. **There is no self-service sign-up.** M8 owns the mail path, so until then
   nothing can email a link. `python -m tools.m4 link <email>` prints one, run
   by somebody with database access. `AUTH_LINK_IN_RESPONSE` would return it
   over HTTP and would let anybody sign in as anybody, so it defaults to false
   and `/health` reports which way it is set. This is the largest real gap in
   M4.
3. **Six bugs were found by writing the tests, two of them in code M4 did not
   write.** They are the part of this report worth reading.

| Found | Severity | Where |
| --- | --- | --- |
| `POST /er/review/{pair_id}` had answered 503 to every call since M1 | **a route that never worked** | §5 |
| `mailbox.revoke` could not delete a mailbox that had ever sent | **disconnect would fail for every real mailbox** | §3 |
| `delete_account` swallowed database errors, so "deleted" could be a lie | **silent data retention** | §4 |
| `/me` reported the platform's send budget as the user's | the exact failure §11.3's own docstring warns about | §3 |
| `as_user`'s cleanup masked the error that caused it | every RLS rejection reported as "transaction is aborted" | §2 |
| A third thing survives erasure and §11.11 named two | a privacy claim that was false as written | §4 |

---

## 1. What was built

| Module | Owns |
| --- | --- |
| `account/rls.py` | `as_user()` — the only door into the per-user role |
| `account/crypto.py` | libsodium secretbox seal/open, and §9.5's redaction filter |
| `account/auth.py` | §11.2's magic link, opaque sessions, `prune`, `describe` |
| `account/mailbox.py` | OAuth, the warmup ladder, the per-user send ceiling, revoke |
| `account/consent.py` | RFC 8058 headers, unsubscribe, domain opt-out |
| `account/portability.py` | §11.11's export and erasure |
| `account/routes.py` | eleven routes |
| `problem.py` | RFC 9457, extracted from `app.py` so the router can share it |

Migration 0007 adds `login_token` and `user_session`, five audit verbs,
`margin_current_user()` / `margin_current_role()`, the `margin_app` role, and
policies on 16 per-user tables plus `work_item` and `quota_ledger`.

## 2. The exit criterion

> RLS asserted by running every query as a second user and expecting zero rows

The sentence does more work than it looks. "Every query" cannot mean "a query
per table somebody remembered": a table added in M5 with no policy would pass a
hand-written list and leak. So the list is loaded **from the migration's own
`OWNED` mapping**, and three guards keep it honest:

- `test_every_per_user_table_is_policed` reads `information_schema` for every
  table carrying a `user_id`, and fails if one is absent from `OWNED` or if
  `OWNED` names a table that does not exist. Both directions.
- `test_rls_is_enabled_but_not_forced` asserts `relrowsecurity` on and
  `relforcerowsecurity` off for all 16 — the deliberate asymmetry that lets the
  control plane run unfiltered as the owner, so that nobody "fixes" it silently.
- `test_the_app_role_cannot_log_in` asserts `NOLOGIN`, not superuser, and **not
  `BYPASSRLS`** — the one attribute that would quietly void the entire file.

Then, per table: Alice reaches her row, Bob counts zero. 16 tables × 2 tests,
plus the write half (`WITH CHECK`: Bob's `UPDATE` matches nothing and his forged
`INSERT` raises), plus the inverse property that §11.1 depends on just as much —
the shared corpus is readable by everybody and **writable by nobody**, because a
per-user policy accidentally applied to `company` would make the product empty.

**`login_token` is unreachable from the request role at all.** A table of live
sign-in credentials has no reason to be reachable from the role that serves
requests; `consume_link` runs as the owner, before any session exists to switch
into.

**A bug in `as_user` that the tests exposed.** When a block raised because a
*statement* failed — an RLS rejection, a missing grant — the transaction was
aborted, so the `finally`'s `RESET ROLE` itself failed and replaced the real
error with `InFailedSqlTransaction`. A caller asking why their insert was
refused was told the transaction was aborted. The cleanup is now tolerant, and
nothing is lost: `SET LOCAL` is transaction-scoped, so the rollback that must
follow an aborted transaction undoes the role switch whether or not those
statements ran.

`python -m tools.m4 exit-test` runs the same check against a **live** database
rather than a migration-built test one, because a policy dropped by hand or a
`BYPASSRLS` grant would pass CI and fail in production. Against the dev
database: 16/16 policed, no leaks, live two-user probe returns 1 and 0.

## 3. The mailbox, and two bugs

**Scopes.** `gmail.send` + `gmail.readonly`, asserted as an exact tuple rather
than a containment check, because a third scope added in passing is precisely
what that assertion is for. An over-broad grant is **refused, not filtered**:
dropping `mail.google.com` from what we store would leave the grant at Google
exactly as broad as it was, and a database that understates what the product can
do is worse than one that admits it.

**Encryption at rest.** The refresh token is sealed with libsodium secretbox, a
fresh nonce per seal, key read from the environment on every call and never
cached — §11.3's "never a module-level variable" taken literally, because a
cached key is a long-lived copy of the one secret in the system sitting in a
namespace every traceback prints. The test searches the **whole row**, not just
the column meant to hold it, because the failure worth catching is a token that
leaked into `display_name` on the way past. A missing `MAILBOX_KEY` refuses the
grant rather than falling back to plaintext.

**Bug: `revoke` could not delete a mailbox that had ever sent.** §11.3 said
"revoke at the provider, *then* delete the row", and `outbox.mailbox_id` is a
plain foreign key with no cascade — so the `DELETE` raised a foreign-key
violation for every mailbox with a sent message, which is every real mailbox.
Found by a portability test whose fixture had an outbox row; it would have
reached production as "disconnect does nothing, with a 503".

The fix is not a cascade. §11.8's forensic question is *which mailbox sent this
message*, and `ON DELETE CASCADE` would make disconnecting a mailbox silently
erase the user's own sending history, while `SET NULL` would leave messages
attributed to nothing. So the **grant** is destroyed unconditionally — after a
revoke the database holds no credential — and the row survives as
`status = 'revoked'` holding no token when something refers to it. Reconnecting
the same address updates that tombstone and restarts `warmup_day` at 1, so
keeping it costs the user nothing. `Revoked` gained a `grant_destroyed` field,
which is the one a caller should check: `row_deleted` is bookkeeping,
`grant_destroyed` is whether a secret is still stored. The route answers 200
when the grant is gone and 502 only when the provider refused.

**Bug: `/me` reported the platform's send budget as the user's.**
`quota.remaining(..., user_id=...)` creates a missing scope row at the
*platform* limit — correct for a resource whose ceiling the control plane
discovers, wrong for this one. A user who had connected nothing was told they
had 100 sends available. This is verbatim the failure `/me`'s own docstring
warns about: "a status bar that showed the platform's remaining budget would
tell a user they have 100 sends left while their own warmup ladder allows
five". `mailbox.sends_remaining` now returns 0 with no connected mailbox and
the ladder's figure otherwise.

**The warmup ladder** is per mailbox (§11.3 correction 1), 5/day rising to
100/day over three weeks, and it drives the per-user send ceiling as the sum of
the user's connected mailboxes' caps — the sum, because a user with two
mailboxes genuinely can send from both, and a lower ceiling would make the
ladder's last step unreachable. Reconnecting an address **restarts** the ladder
at day 1: a reconnect is usually a new grant on a mailbox whose reputation this
product knows nothing about, and starting at 5 a day costs a week where
guessing wrong costs a sending identity.

**Revoke, against a stub.** `TokenExchange` is a protocol and the suite drives a
recorder, so the *ordering* is observed rather than assumed — the provider is
called with the real token, and only then does the grant go. A provider failure
leaves the row in `status = 'error'` **holding its grant**, so a retry can
revoke it; deleting first would leave a live grant the product can no longer
see, which is strictly worse than an error the user can retry.

## 4. Export and erasure

**The export carries the bindings**, and that is the test worth naming. The
product's whole claim about itself is that every sentence is bound to a fact
with a source; an export without `draft_binding` is an export of prose rather
than of provenance. It does **not** carry the shared corpus — §11.1's "one copy,
read by every user" is not the user's to take — and the fact ids point into it,
which the export's own note says. Every query runs inside `as_user`, so what the
file contains is exactly what the policies would serve, which makes it
impossible for the export to drift from the RLS boundary.

**Bug: a third thing survives erasure, and §11.11 named two.** `product_event`
is `ON DELETE SET NULL` in migration 0001, deliberately, so §11.9's activation
and retention metrics are not recomputed from a cohort that shrinks every time
somebody leaves. That is defensible — the surviving row says "somebody signed
in", not who — but §11.11's claim is that what survives is *named in the privacy
policy rather than discovered*, and a survivor the response did not mention made
that claim false. `DELETE /me` now counts it as
`product_events_kept_without_an_owner`, §11.11 lists three exceptions, and a
test asserts the row survives with a NULL owner.

**Bug: `delete_account` swallowed database errors.** Its `except Exception`
around the per-mailbox revoke was meant to tolerate a *provider* failure — but
`mailbox.revoke` already absorbs those and reports them in its return value, so
the only exceptions reaching that line were database errors. Swallowing one left
the transaction aborted, every later statement failed silently, and the response
still said `"deleted": true`. Narrowed to `LookupError`. A database failure now
reaches the route, which answers 503 and deletes nothing.

**A provider refusal does not block the deletion**, and that goes the other way
from §11.3's single-mailbox revoke on purpose: there the user asked to
disconnect one mailbox and can retry; here they have asked to leave, and
refusing because Google is returning 500s would hold a person's data hostage to
a third party's availability. Counted, audited, named in the response.

## 5. §11.5, and the route that had never worked

**The loop that matters.** `test_an_unsubscribe_removes_the_company_from_
retrieval` is the product claim, and it spans M3 and M4: before the click the
company is a retrieval candidate, after it the same query over the same corpus
returns nothing. Not because the send path checked a list — because the company
is no longer retrievable, in **both arms**, asserted by driving `w_lex` to each
extreme. A one-click unsubscribe that only wrote a row would be a promise kept
in the database and broken by the next tick.

The address is stored as a sha256: a suppression list held in plaintext would
make the opt-out itself the largest collection of verified addresses in the
database. The response names nobody — no address, no user id, no draft id —
because the route takes no session, and a response that disclosed whose outreach
it ended would turn a recipient's own opt-out link into a way to find out who
had bought their address. An unknown token and a spent one are indistinguishable.

**The route that had never worked.** While widening §9.10's audit vocabulary for
M4, `POST /er/review/{pair_id}` turned out to write
`audit_log.action = 'er.human_merge'`, which migration 0001's CHECK on that
column did not permit. The insert raised, the route answered **503 to every call
it was ever given**, and nothing noticed because no test had exercised it. It
has been in the repository since M1.

The fix is not "widen the constraint to admit the dotted name". §9.10's
vocabulary is a closed list of *kinds* of action, deliberately small enough that
a reader can hold it, and adding a member per decision value would make it grow
with the ER model. The action is now `er_decision` and the verdict travels in
the subject beside the pair. What was actually missing was a guard:
`test_the_audit_vocabulary_covers_every_action_the_code_writes` scans the
package for every action literal and attempts each insert, so a vocabulary and a
caller that disagree now fail in CI rather than in production.

## 6. §10.2's criteria

| Criterion | Result |
| --- | --- |
| Sign-in | **pass** — 23 tests; a link spent exactly once under real contention (two connections, not two calls) |
| Mailbox connect | **pass** — 33 tests; encrypted at rest, over-broad scopes refused, warmup from day 1 |
| Per-user quota | **pass** — the ceiling is the sum of the user's mailbox caps, charged per user, and it is a limit rather than a number on a screen |
| RLS, second user, zero rows | **pass** — 48 tests, 16 tables, from the migration's own list |
| **Revoke verified at Google** | **NOT VERIFIED** — against a stub only; see below |

**On the one that fails.** §10.2's emphasis is on *verified at Google*, and it
is the right emphasis: a product can delete its own row and call the mailbox
disconnected while the grant is still live at the provider. What M4 can prove is
that the provider is called with the real token before anything local is
destroyed, and that a refusal leaves the grant retriable. What it cannot prove
is that Google accepts the call, because §0.4 means nothing here has ever held a
real grant. The test is `test_revoke_calls_the_provider_before_deleting_the_row`,
the stub is twenty lines, and the cell stays open until somebody connects a real
mailbox and watches it disappear from their Google account permissions page.

## 7. Open after M4

- **No self-service sign-up until M8.** The largest gap, repeated here because
  it is easy to read past: there is no way to email a magic link.
- **Revoke against the real endpoint, unverified** (§6).
- **`GoogleOAuth` has never run.** The twenty lines that POST to
  `oauth2.googleapis.com` are exercised only through the protocol's stub. The
  shape of a real error response — and therefore whether the 503 path says
  anything useful — is unknown.
- **The mailbox key has no rotation path.** `MAILBOX_KEY` losing its value means
  every stored grant must be reconnected, and there is no re-seal command. For a
  deployment with one user that is a footnote; it is not a footnote later.
- **`advance_warmup` is not idempotent within a day**, by decision: the
  alternative is a column nobody else needs. A double-advance costs one day of
  warmup and `tools/m4.py warmup` prints what it did.
- **§11.9's D7 return is unmeasurable here** — it needs seven days of a real
  user. `user_session.last_seen_at` is the column it will come from.
- **`role = 'admin'` has no route that grants it.** The RLS policies and the
  tests cover the admin case; promoting a user is a manual `UPDATE`. S6 is M7.
