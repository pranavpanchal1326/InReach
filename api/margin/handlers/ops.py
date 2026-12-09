"""The `alert` stage — §9.4's four conditions, evaluated in the tick.

One handler, four queries, and two properties worth the module.

**1. It is a work item rather than a background thread**, like `retain` and for
the same reason ADR-0002 gives: the schedule lives outside the compute, the
Space sleeps, and anything that is not a row in `work_item` does not happen.
An alert evaluator on a timer inside the process would stop existing the first
time the Space was evicted, and §9.4's third condition is precisely about the
process not being there.

**2. It cannot see one of the four, and it says so in its own result.**
"No successful tick in 2 h" is false by construction here: `/tick` records its
liveness watermark in the same tick that leases this item, so the condition
this handler is least able to judge is the one whose severity is highest. The
result carries `blind_to` naming it, and `margin.ops.alerts`' docstring has
the argument. The reader that *can* see it is outside the tick —
`.github/workflows/tick.yml` posts to `/ops/alerts/evaluate` after the tick,
and a curl that cannot reach the Space at all fails that job, which is the same
fact arriving by a different route.

**It fails loudly**, like `retain`: an alert evaluator that silently stopped
would leave a system that looks quiet because nothing is looking. A raise here
lands the row in `failed` with the reason in `last_error`, which is itself
visible in §9.3's first number.
"""

from __future__ import annotations

from typing import Final

from sqlalchemy.orm import Session

from margin.handlers import register
from margin.ops import alerts as alerts_mod
from margin.work import Lease

#: The condition an in-tick evaluation cannot observe. Named rather than
#: described, so the result is machine-readable and the soak can assert it.
BLIND_TO: Final[tuple[str, ...]] = ("tick_stale",)


@register("alert")
def handle(session: Session, lease: Lease) -> dict[str, object]:
    """Evaluate §9.4's four and move the episodes."""
    out = alerts_mod.evaluate(session, observed_by="tick")
    return {
        "opened": out["opened"],
        "closed": out["closed"],
        "firing": [a["alert_key"] for a in out["firing"]],
        "conditions": len(alerts_mod.CONDITIONS),
        "blind_to": list(BLIND_TO),
        "work_id": lease.work_id,
    }
