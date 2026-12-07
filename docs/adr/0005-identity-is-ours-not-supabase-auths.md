# ADR-0005 — Identity is ours, not Supabase Auth's

- **Status:** accepted
- **Date:** 2026-12-07
- **Diverges from:** §11.2 — "Supabase Auth, already in the stack" and
  "**Sessions** are Supabase JWTs, short-lived, refreshed in an httpOnly cookie"
- **Implements:** §11.2's *policy* in full — magic link only, no password
  chosen, stored, hashed, reset or leaked
- **Cited by:** `margin/account/auth.py`, `margin/account/__init__.py`,
  `margin/models.py` (`LoginToken`, `UserSession`), migration 0007

## Context

§11.2 decides two things and only one of them is a product decision.

The product decision is **magic link only**: no password is chosen, stored,
hashed, reset or leaked, and "the entire credential-handling surface of the
product disappears". For a product whose users are students signing up once,
that is right, and nothing here touches it.

The second is an implementation note that reads like part of the first:
*Supabase Auth, already in the stack, free to 50,000 monthly active users*, with
sessions as Supabase JWTs. M4 had to build against that sentence and it does
not hold, for three reasons that are about this repository rather than about
Supabase.

**1. The test suite cannot reach it.** §13's discipline is "fake the network,
never the database", and the whole suite runs against a local Postgres that
`tests/conftest.py` drops and rebuilds per run. Supabase Auth lives in a
`auth.users` table inside a hosted project, reached over the network, with no
local equivalent. Three ways out, all bad: stub the auth client and test
nothing (sign-in is the one place where "the token was spent exactly once"
is the property worth asserting, and a stub asserts it about the stub); run the
suite against a shared hosted project (CI that fails when somebody else is
testing, and credentials in the repository, which §0.4 forbids); or run
Supabase locally in Docker (a second container, a second migration system, and
the `auth` schema's own migrations outside Alembic's forward-only discipline in
§11.13). **803 tests** currently run against one Postgres container that
`ops/pg.sh up` starts.

**2. RLS needs the user id to be ours.** §11.1's boundary is enforced by
row-level security on `user_id`, and migration 0007's policies compare
`app_user.user_id` against a session GUC. With Supabase Auth the authoritative
id lives in `auth.users.id` and `app_user.user_id` becomes a mirror of it,
which means every policy depends on a foreign key into a schema this
repository does not migrate, and a user who exists in one and not the other is
a row nobody can see or delete. §10.2's M4 exit test — "RLS asserted by running
every query as a second user and expecting zero rows" — would be asserting it
about a join whose other side is not under test.

**3. A JWT cannot be revoked, and §11.11 needs revocation.** A short-lived JWT
is valid until it expires, by construction: there is no server-side state to
change. `DELETE /me` has to end every session *now* — it is the moment a person
has asked to leave — and §11.8's forensics want "this session ended at 14:02",
which an expiry time cannot express. Supabase's answer is a refresh-token
revocation list plus a short access-token TTL, which is an opaque server-side
session with extra steps, reached through someone else's API.

None of this is a criticism of Supabase Auth, and the Postgres database, PostgREST
and storage that §11.2's "already in the stack" refers to are unchanged. The
narrow claim is that **identity is the one part of the stack whose state the RLS
boundary and the test suite both need to own.**

## Decision

Magic-link identity is implemented in this repository, in `margin.account.auth`,
against two tables in Appendix B.

- **`login_token`** — `token_sha256`, `email`, `created_at`, `expires_at`,
  `consumed_at`. The token is 32 random bytes, returned exactly once, and
  stored only as a sha256. Spending it is a single
  `UPDATE … SET consumed_at = now() WHERE … AND consumed_at IS NULL RETURNING`,
  so of two simultaneous requests the second gets no row. TTL 15 minutes, at
  most 5 outstanding per address.
- **`user_session`** — `session_sha256`, `user_id`, `created_at`, `expires_at`,
  `last_seen_at`, `revoked_at`. Opaque, server-side, 14 days, carried in an
  `HttpOnly` `SameSite=Lax` cookie. **Revoked, not deleted**: `revoked_at` is
  the forensic record §11.8 asks for, and `auth.prune` removes a session 30
  days after expiry.
- `margin_app` holds **no grant at all** on `login_token`. A table of live
  sign-in credentials has no reason to be reachable from the role that serves
  requests; `consume_link` runs as the owner, before any session exists to
  switch into.

The product-visible behaviour is §11.2 as written. What changed is who stores
the token.

## Consequences

**Gained.** Sign-in is testable: `tests/test_m4_auth.py` asserts that a link is
spent exactly once under real contention (two connections, not two calls), that
nothing is stored in a usable form, and that expired, spent and never-issued
links are indistinguishable from outside. `DELETE /me` genuinely ends every
session. The RLS boundary compares `user_id` against a value from a table this
repository migrates, which is what makes §10.2's exit test meaningful.

**Lost.** Three things Supabase Auth would have supplied are now ours to build
or to forgo: the email delivery of the link itself (M8 owns the mail path, so
until then `python -m tools.m4 link <email>` prints it — see below), OAuth
sign-in providers, and MFA. None is in scope before M10, and all three remain
possible: the magic link is one row and one route, and an additional sign-in
method adds a row to `app_user` rather than replacing this.

**The uncomfortable part, stated plainly.** Until M8 there is no way to email a
link, so there is no self-service sign-up. `AUTH_LINK_IN_RESPONSE` can return
the link in `POST /auth/magic-link`'s body and **defaults to false**, because on
a reachable deployment that flag lets anybody sign in as anybody by typing their
address; `/health` reports which way it is set. The supported path is
`tools/m4.py link`, run by somebody with database access. That is a real
limitation of M4 rather than a detail, and it is the one thing on this page that
a reader should check has been fixed before believing the product can be signed
up for.

**What would reverse this.** If §11.2's Supabase Auth is wanted back — for
OAuth providers, most likely — the migration is one-directional and cheap in the
right order: `app_user.user_id` stays authoritative, `auth.users.id` becomes a
nullable column beside `email`, and `authenticate` gains a second branch that
verifies a JWT and resolves it to the same `Principal`. Nothing in the RLS
boundary, the export, or the erasure path changes. The expensive direction is
the other one, which is why this decision was made in M4 rather than deferred.
