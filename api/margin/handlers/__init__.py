"""The handler registry.

§7.1's one architectural rule: nothing calls the next stage directly. A handler
takes a `Lease` and a `Session` and returns a short summary; enqueueing the
next stage is a row it writes, not a function it calls.

**A kind with no handler fails loudly.** §9.11 says a retention job that
silently stops is indistinguishable from one that is working, and the same is
true of a stage: an item whose kind nobody implements must land in `failed`
with that said in `last_error`, never in `done`.

M0 implements the control plane, not the stages (§10.1 principle 2 — "the
control plane precedes the data"). The kinds in `margin.work.PRIORITY` that
have no handler here are M1–M6's, and they are listed in `UNIMPLEMENTED` so
that the failure message names the milestone rather than looking like a bug.

M3 implements `embed` in `margin.handlers.retrieval`, and it is gone from
`UNIMPLEMENTED` accordingly. It is **not** in `work.USER_SCOPED` either, for
the reason §11.1 gives: `embedding` is a shared-corpus column, one copy read by
every user, so the work that fills it carries no `user_id`. A per-user embed
stage would encode the same company once per user.

M2 implements `enrich` in `margin.handlers.emails`, and it is gone from
`UNIMPLEMENTED` accordingly. It is also no longer in `work.USER_SCOPED`: the
tables it fills are shared-corpus tables, and that constant says why.

M6 implements `generate` and `gate` in `margin.handlers.generation`, and both
are gone from `UNIMPLEMENTED` accordingly. They stay in `work.USER_SCOPED`,
where §7.11's enum put them and where Appendix B agrees: `draft`,
`draft_sentence`, `draft_binding` and `gate_result` are all in the per-user
half, so a letter is one user's work in a way an embedding is not.

M5 adds a kind §7.1's DAG does not have — `score`, in
`margin.handlers.scoring` — and so it was never in `UNIMPLEMENTED` to be
removed from. The stage between retrieval and generation was folded into
"ranking" in the prose and had no work kind; it needs one because scoring a
whole candidate set against a profile is minutes of work and the tick is
bounded.

M8 implements `send` in `margin.handlers.delivery`, and `UNIMPLEMENTED` is
now **empty** — every kind in §7.1's DAG has a handler. The dictionary stays
rather than being deleted: it is the mechanism that makes an unimplemented
stage fail loudly with a milestone named, and a future kind added to
`work.PRIORITY` with no handler should land in `failed` saying which milestone
owes it rather than looking like a bug. `send` stays in `work.USER_SCOPED`,
where §7.11's enum put it and where Appendix B agrees: `outbox`, `thread` and
`message` are all in the per-user half.

M9 implements three kinds §7.1's DAG does not have — `poll`, `reply` and
`resurface`, in `margin.handlers.replies` — so, like M5's `score`, they were
never in `UNIMPLEMENTED` to be removed from. §11.4 was written after §7.1 and
its loop has stages the original graph never drew. `poll` and `reply` are in
`work.USER_SCOPED` and `resurface` is not, and that constant says why.

M10 adds `alert`, in `margin.handlers.ops`, and it is the fourth kind §7.1's
DAG does not have. It is not in `work.USER_SCOPED`, by §11.1's test applied
once more: `alert_event` is platform-owned (Appendix B's third group), one copy
read by whoever is on call, and an alert about a dead control plane is nobody's
user's alert. It is also the one handler that reports a condition it cannot
observe rather than evaluating four and claiming four; its docstring says why.

M1 implements four of them — `ingest`, `extract`, `resolve`, `backfill` — in
`margin.handlers.data`, and they are gone from `UNIMPLEMENTED` accordingly. One
of those four, `extract`, completes with a count of zero because gap **G4**
leaves it nothing to do; that is reported in its summary rather than by leaving
it in `UNIMPLEMENTED`, because the two conditions are different and an operator
needs to be able to tell them apart. A kind nobody has written must fail; a
wired stage with an empty queue must not.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from sqlalchemy.orm import Session

from margin.work import Lease

#: kind -> handler
Handler = Callable[[Session, Lease], dict[str, object]]

HANDLERS: Final[dict[str, Handler]] = {}

#: Declared in §7.1's DAG, built later. The milestone each belongs to, so a
#: `failed` row explains itself.
UNIMPLEMENTED: Final[dict[str, str]] = {}


class NoHandler(RuntimeError):
    """Raised for a kind nothing implements. Caught by the tick, which fails
    the row rather than the whole tick: one unknown kind must not stop the
    queue."""


def register(kind: str) -> Callable[[Handler], Handler]:
    def decorate(fn: Handler) -> Handler:
        if kind in HANDLERS:
            raise RuntimeError(f"two handlers registered for {kind!r}")
        HANDLERS[kind] = fn
        return fn

    return decorate


def handler_for(kind: str) -> Handler:
    try:
        return HANDLERS[kind]
    except KeyError:
        milestone = UNIMPLEMENTED.get(kind)
        if milestone:
            raise NoHandler(f"work kind {kind!r} is not implemented yet ({milestone})") from None
        raise NoHandler(f"work kind {kind!r} is unknown") from None


def implemented() -> list[str]:
    return sorted(HANDLERS)


_loaded_extra = False


def load_extra() -> list[str]:
    """Import the handler modules named in `MARGIN_EXTRA_HANDLERS`.

    Idempotent, and it raises rather than warns: a worker that silently fails
    to load a stage would run a shorter pipeline than the one it was deployed
    with, and the queue would fill with `failed` rows for a kind that is in
    fact implemented.
    """
    global _loaded_extra
    if _loaded_extra:
        return []
    import importlib

    from margin.config import settings

    names = [n.strip() for n in settings().extra_handler_modules.split(",") if n.strip()]
    for name in names:
        importlib.import_module(name)
    _loaded_extra = True
    return names


# Importing the module registers the handler. Keep these at the bottom: a
# handler module imports `register` from here.
from margin.handlers import data as _data  # noqa: E402,F401
from margin.handlers import delivery as _delivery  # noqa: E402,F401
from margin.handlers import emails as _emails  # noqa: E402,F401
from margin.handlers import generation as _generation  # noqa: E402,F401
from margin.handlers import ops as _ops  # noqa: E402,F401
from margin.handlers import replies as _replies  # noqa: E402,F401
from margin.handlers import retain as _retain  # noqa: E402,F401
from margin.handlers import retrieval as _retrieval  # noqa: E402,F401
from margin.handlers import scoring as _scoring  # noqa: E402,F401
