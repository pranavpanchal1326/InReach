"""M8 — Delivery. §7.10, §11.5's headers, and the guard that outranks both.

Six modules, and the split follows the four questions a send has to answer in
order:

| Module | Question |
|---|---|
| `guard` | may this ever be sent? — the allowlist, suppression, the two rate limits |
| `window` | may it be sent *now*? — §11.6's two clocks |
| `auth` | will it authenticate? — SPF/DKIM/DMARC on the sending domain |
| `render` | what exactly are the bytes? — §11.5's plain-text letter and RFC 8058's headers |
| `outbox` | the transactional record and its state machine |
| `transport` | the provider, behind a protocol |
| `bounce` | what the failure means, and what it teaches the waterfall |

The handler that drives them is `margin.handlers.delivery`, registered against
the `send` work kind — the last kind that was in `handlers.UNIMPLEMENTED`.

**Nothing in this package sends to a real founder**, and that is enforced
twice: `SEND_ENABLED` defaults false and `assert_sendable` denies by default
against an empty allowlist. §0.4 is a control, not a policy.
"""

from __future__ import annotations
