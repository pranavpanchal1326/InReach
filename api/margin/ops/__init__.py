"""M10 — Operate. The operator's surface: §9.3's dashboard, §9.4's alerts,
§9.6's erasure and §11.10's legal documents.

Four modules, and the reason they are one package rather than four additions
to existing ones is that they share a reader. Everything in here is read or
called by somebody *operating* the system — an on-call human with no account,
a cron job, a data principal exercising a right — and none of it is read by a
user doing outreach. §9.3's whole discipline is "one dashboard, six numbers",
and a package boundary is the cheapest way to keep a seventh number from being
added to it by somebody who only meant to add a field to `/health`.

- `dashboard` — §9.3's six numbers. Exactly six, asserted.
- `alerts` — §9.4's four conditions, as episodes that open and close.
- `erase` — §9.6's right to erasure, with the tombstone that makes it stick.
- `legal` — §11.10's four documents, served from `docs/legal/`.
"""

from __future__ import annotations
