"""M4 — the account layer. Part XI.

> Version 3.0 specified a pipeline that ran. This part specifies the product
> that a person signs into, connects their mailbox to, and is answerable for.

One rule decides everything in this package (§11.1):

> **The corpus is shared. Everything derived from a person is theirs.**

The modules follow the mechanisms that make that true, not the screens that
display it:

- `rls` — the boundary itself. `as_user()` is the only way into the per-user
  role, and migration 0007's policies are the enforcement. Everything else in
  this package goes through it.
- `auth` — §11.2's magic link, owned here rather than at Supabase (ADR-0005),
  and sessions as hashes that are revoked rather than deleted.
- `crypto` — §11.3's libsodium secretbox. A refresh token at rest is useless
  without the key, so a database dump alone is useless.
- `mailbox` — §11.3. The promise is *the letter comes from you*, and this is
  the module that decides whether that is true: minimal scopes, revoke at the
  provider **then** delete locally, and a warmup ladder that is per mailbox
  because the reputation being built is the user's.
- `consent` — §11.5. One-click unsubscribe, global suppression, and the reason
  retrieval already honours it (M3's `search`).
- `portability` — §11.11. Export is one JSON file; deletion revokes at the
  provider on the way out and leaves `suppression` and `audit_log` standing.
- `routes` — Appendix C's IDENTITY, MAILBOX and recipient blocks.

**What M4 does not build.** Profile intake is M5 and ranking is later: this
milestone creates the *owner* of a profile, not the profile's contents. §10.2
moves it fourth on purpose — "every table after it needs `user_id`, and
retrofitting an owner column across a live schema is the most expensive
migration in this list".
"""

from __future__ import annotations

from margin.account.rls import as_user, current_user

__all__ = ["as_user", "current_user"]
