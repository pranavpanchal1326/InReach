"""M2 — the founder-email waterfall (`docs/04` §waterfall, `docs/21`).

The package is split by *what a stage costs*, which is also the order
`margin.emails.waterfall` runs them in:

- `names` — parsing and pattern expansion. Pure, no I/O.
- `patterns` — per-domain posteriors and the bounce loop. Database only.
- `discover` — artefacts with an author field. Network, robots-checked.
- `dnsq` — MX, SPF, DMARC. Network, free, no mail server touched.
- `providers` — what a `RCPT` answer is worth at this domain's provider.
- `smtp_probe` — catch-all first, then `RCPT`. The only rung with a price.
- `waterfall` — the ladder, the six statuses, and persistence.

`waterfall` is the only module a caller outside this package should need.
"""

from __future__ import annotations
