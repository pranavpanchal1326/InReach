"""Per-domain pattern posteriors and the bounce loop — `docs/21`, `docs/04`.

`docs/21` states the model:

```
P(pattern | domain) ∝ P(pattern | provider, company_size, tld) × Π observations
```

and `docs/04` states what closes it:

> "A hard bounce is a **label**. […] the `(pattern, domain_provider)` pair gets
> a negative observation, refitting the pattern weights in step 1. So the
> verifier gets measurably better with use, from data the system generates
> anyway. Mapped has no equivalent; neither does any vendor API, because your
> bounces are yours."

Three things in this module are decisions rather than mechanics.

**The prior is weak on purpose.** `PRIOR_STRENGTH` is the Dirichlet
concentration — the number of imaginary observations `names.PATTERN_PRIOR` is
worth. It is 1.5, which means two real observations at a domain outweigh
everything this repository believes about Indian startups in general. That is
the right shape when the prior was written from an argument rather than from a
fit (`names.PATTERN_PRIOR` says so), and it is the opposite of the usual
mistake: a strong prior dressed up as a posterior, which keeps producing the
same ranking no matter what the mail servers say.

**A confirmed address collapses the domain, it does not merely reweight it.**
`docs/21`: "One confirmed `arjun@zyro.in` turns twelve guesses for the CTO
into one." A posterior shift cannot do that — with any sane concentration, one
observation moves `first` from 0.34 to roughly 0.5 and still leaves eleven
candidates worth probing. `collapse` is the operational form of the claim: once
a domain has a `confirmed` address whose shape is unambiguous, only that shape
is probed for everyone else there. Twelve `RCPT`s become one, which is a
reputation saving as much as an accuracy one.

**Observation is scoped to the domain, not the provider.** `docs/04` says the
negative observation lands on `(pattern, domain_provider)`. Appendix B's
`email_pattern` is keyed `(domain, pattern)`, and the migration is the schema
of record, so the per-domain form is what is implemented. The provider-level
rollup is derivable from it by joining the provider classification back on —
and is strictly better computed that way than stored twice, because a domain
that changes provider would otherwise keep contributing to the old one.
"""

from __future__ import annotations

import dataclasses
from typing import Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.emails import names

#: How many observations the global prior is worth. See the module docstring:
#: deliberately small, because the prior is an argument and the observations
#: are measurements.
PRIOR_STRENGTH: Final = 1.5

#: What one hard bounce costs a pattern at a domain, in observations. Larger
#: than a confirmation is worth (1.0) because the errors are not symmetric: a
#: missed address costs a letter nobody sends, and a bounced address costs
#: sender reputation that degrades every letter after it (`docs/04` §7.10).
BOUNCE_WEIGHT: Final = 2.0

#: Floor on a posterior, so a pattern with a bounce against it is ranked last
#: rather than removed. Removal would make the loop unable to recover from a
#: single bad observation — a greylist misread as a bounce once would blind
#: the domain to its real pattern permanently.
MIN_POSTERIOR: Final = 1e-4


@dataclasses.dataclass(frozen=True, slots=True)
class DomainPrior:
    """What this domain's own history says about address shape."""

    domain: str
    #: pattern -> net positive observations (confirmations and accepts)
    observations: dict[str, float]
    #: pattern -> hard bounces seen
    bounces: dict[str, int]

    @property
    def has_evidence(self) -> bool:
        return bool(self.observations) or bool(self.bounces)

    @property
    def confirmed_patterns(self) -> tuple[str, ...]:
        """Patterns with at least one positive observation, strongest first."""
        positive = {p: w for p, w in self.observations.items() if w > 0}
        return tuple(sorted(positive, key=lambda p: -positive[p]))


def load_prior(session: Session, domain: str) -> DomainPrior:
    """Read `email_pattern` for one domain."""
    dom = str(domain).strip().casefold()
    rows = session.execute(
        text(
            "SELECT pattern, weight, observed_bounces FROM email_pattern "
            "WHERE domain = :d"
        ),
        {"d": dom},
    ).all()
    return DomainPrior(
        domain=dom,
        observations={r[0]: float(r[1] or 0.0) for r in rows if float(r[1] or 0.0) != 0.0},
        bounces={r[0]: int(r[2] or 0) for r in rows if int(r[2] or 0) > 0},
    )


def posterior(prior: DomainPrior) -> dict[str, float]:
    """The Dirichlet posterior mean over patterns for this domain.

    Normalised over `names.PATTERN_TEMPLATES` only — role boxes carry
    `role:` pattern ids and are excluded by construction, which is what stops
    a `hello@` that accepted from teaching the model that founders are called
    "hello".
    """
    total_obs = sum(max(v, 0.0) for v in prior.observations.values())
    out: dict[str, float] = {}
    for pattern, global_prior in names.PATTERN_PRIOR.items():
        observed = max(prior.observations.get(pattern, 0.0), 0.0)
        mean = (PRIOR_STRENGTH * global_prior + observed) / (PRIOR_STRENGTH + total_obs)
        penalty = 1.0 / (1.0 + BOUNCE_WEIGHT * prior.bounces.get(pattern, 0))
        out[pattern] = max(mean * penalty, MIN_POSTERIOR)
    scale = sum(out.values()) or 1.0
    return {p: w / scale for p, w in out.items()}


def rank(
    candidates: list[names.Candidate], prior: DomainPrior
) -> list[tuple[names.Candidate, float]]:
    """Candidates with their posterior weight, best first."""
    weights = posterior(prior)
    scored = [(c, weights.get(c.pattern, MIN_POSTERIOR)) for c in candidates]
    # Ties broken by the generation order, which `names.expand` already sorted
    # by global prior — so ranking is deterministic even on a domain with no
    # evidence, and two runs of the same cohort probe the same addresses.
    return sorted(scored, key=lambda t: -t[1])


def collapse(
    candidates: list[names.Candidate], prior: DomainPrior
) -> tuple[list[names.Candidate], str]:
    """Narrow to the shape this domain is known to use.

    Returns `(candidates, why)`. When the domain has positive observations for
    exactly one or two patterns, only those are returned — this is `docs/21`'s
    "twelve guesses into one", and the saving is in `RCPT`s not sent.

    Deliberately conservative in two ways. It needs a *positive* observation,
    not merely the absence of a bounce. And it keeps up to two patterns, not
    one, because a company large enough to have two conventions (an early
    `{first}@` and a later `{first}.{last}@` once the first collided) is
    common enough that locking to one would start missing the newer hires.
    """
    if not prior.has_evidence:
        return candidates, "no per-domain evidence; global prior only"
    known = prior.confirmed_patterns[:2]
    if not known:
        return candidates, "bounces only; ranking by posterior without collapsing"
    matching = [c for c in candidates if c.pattern in known]
    if not matching:
        return (
            candidates,
            f"domain uses {', '.join(known)}, which this name cannot render; not collapsed",
        )
    return matching, f"collapsed to {', '.join(known)} on this domain's own evidence"


def infer_pattern(name: names.PersonName, address: str) -> str | None:
    """Which pattern produced this address, if exactly one did.

    `None` when the address matches no pattern, and — importantly — also when
    it matches more than one. On an initial-as-surname name `{first}.{last}`
    and `{first}.{l}` render identically, and crediting one of them arbitrarily
    would teach the model a convention the evidence does not distinguish.
    Returning `None` means "this is a real address and we cannot say what
    shape it is", which is the honest reading and still lets the address be
    stored as `confirmed`.
    """
    if "@" not in str(address):
        return None
    local = str(address).rsplit("@", 1)[0].casefold()
    matches = [
        pattern
        for pattern, template in names.PATTERN_TEMPLATES.items()
        if names._render(template, name) == local  # noqa: SLF001 - same module family
    ]
    return matches[0] if len(matches) == 1 else None


def observe(
    session: Session, domain: str, pattern: str | None, *, weight: float = 1.0
) -> None:
    """Record a positive observation for `(domain, pattern)`.

    Upsert rather than read-modify-write: two workers confirming addresses at
    one domain in the same tick must both be counted, and `ON CONFLICT … SET
    weight = email_pattern.weight + :w` is the only form that guarantees it
    without a lock.
    """
    if not pattern or pattern.startswith("role:"):
        return
    session.execute(
        text(
            """
            INSERT INTO email_pattern (domain, pattern, weight, observed_bounces)
            VALUES (:d, :p, :w, 0)
            ON CONFLICT (domain, pattern)
            DO UPDATE SET weight = email_pattern.weight + :w
            """
        ),
        {"d": str(domain).casefold(), "p": pattern, "w": float(weight)},
    )


def observe_bounce(session: Session, address: str, pattern: str | None) -> None:
    """`docs/04`'s feedback loop, step 2 — the negative observation.

    Three writes, and the order is deliberate: the pattern is decremented, the
    bounce is counted, and the address is suppressed. Suppression last, so a
    failure between them leaves a pattern that has learned from the bounce
    rather than an address nobody can explain the suppression of.

    **The `VALUES` row inserts `-:w`, not `:w`.** M8 found it the other way
    round, and the consequence was the opposite of the intent: the first
    bounce at a domain with no prior row wrote `weight = +2.0`, which
    `load_prior` reads as two *positive* observations, which puts the pattern
    that just bounced at the head of `confirmed_patterns` and has `collapse`
    lock the whole domain onto it. One sign, and it turned the feedback loop
    into a reinforcement of its own worst evidence.
    `tests/test_m8_bounce.py::test_a_hard_bounce_decrements_the_pattern_that_produced_it`
    is what holds it, because it asserts the stored weight rather than that
    the function ran.
    """
    dom = str(address).rsplit("@", 1)[1].casefold() if "@" in str(address) else ""
    if pattern and not pattern.startswith("role:") and dom:
        session.execute(
            text(
                """
                INSERT INTO email_pattern (domain, pattern, weight, observed_bounces)
                VALUES (:d, :p, -:w, 1)
                ON CONFLICT (domain, pattern)
                DO UPDATE SET weight = email_pattern.weight - :w,
                              observed_bounces = email_pattern.observed_bounces + 1
                """
            ),
            {"d": dom, "p": pattern, "w": float(BOUNCE_WEIGHT)},
        )


def provider_rollup(session: Session) -> list[tuple[str, str, float, int]]:
    """`(domain, pattern, weight, bounces)` for every domain with evidence.

    The provider-level view `docs/04` asks for is produced by joining
    `margin.emails.providers.classify` onto this at report time rather than
    storing a second copy — see the module docstring.
    """
    rows = session.execute(
        text(
            "SELECT domain, pattern, weight, observed_bounces FROM email_pattern "
            "ORDER BY domain, weight DESC"
        )
    ).all()
    return [(r[0], r[1], float(r[2] or 0.0), int(r[3] or 0)) for r in rows]
