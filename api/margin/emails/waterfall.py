"""The founder-email waterfall — `docs/04` §waterfall, `docs/21` §verification.

Ordered so that **free and zero-risk comes before anything that touches a mail
server**, which is `docs/04`'s own first sentence about it:

```
0  suppression        global, checked first — an opt-out outranks the ladder
1  discovery          artefacts: git commits, security.txt, HN, MCA filings
2  pattern generation names.expand, ranked by this domain's posterior
3  DNS / MX           free; no MX ends the domain here
4  provider           decides whether step 6 can mean anything at all
5  catch-all probe    nonsense address first, so a 250 later is informative
6  RCPT TO            non-catch-all only; never DATA
```

Steps 0–4 contact no mail server. By the time one is contacted, the number of
candidates has already been cut by the domain's own history (`patterns.collapse`
— "twelve guesses into one") and by its MX records, which is the whole reason
the order is this way round: every rung removes work from the rung below it,
and the last rung is the one with a price.

## The status vocabulary, and a conflict resolved

`docs/04` §6 names five statuses — `confirmed`, `verified`, `probable`,
`unverifiable`, `invalid`. Migration `0001` writes six into a `CHECK`
constraint — `confirmed`, `inferred`, `guessed`, `unverifiable`, `suppressed`,
`bounced` — and Appendix B is "generated from the Alembic migrations in CI,
never hand-edited", which makes the migration the schema of record and the six
the vocabulary. M2's exit test asking for "the **six**-status distribution"
agrees with the migration, so the conflict is in `docs/04`'s prose and is
resolved in the migration's favour. The mapping, recorded here because this is
the module that performs it:

| `docs/04` | here | why |
| --- | --- | --- |
| `confirmed` | `confirmed` | identical: observed in an artefact the person authored |
| `verified` | `inferred` | a positive signal from a server we did not write; the mailbox is inferred from its answer, never witnessed |
| `probable` | `guessed` | pattern plus a live MX, with nothing having adjudicated it |
| `unverifiable` | `unverifiable` | identical: the domain *cannot* adjudicate — catch-all, opaque provider, or port 25 unreachable |
| `invalid` | `bounced` | the server refused the mailbox, or mail to it hard-bounced |
| — | `suppressed` | the sixth, and not a verification outcome at all: the address or its domain is in the global `suppression` table |

`suppressed` is checked **first** and never overwritten by a later rung. An
opt-out is not a fact about a mailbox's existence and must not be competed
with by one — `docs/11`'s suppression table is global precisely so that one
person's "stop" cannot be undone by another user's pipeline discovering the
address again.

## What the ladder refuses to conclude

- **A blocked port 25 is never a fact about the domain.** `docs/21` point 3:
  residential ISPs and the big clouds block outbound 25. A prober that cannot
  connect records `unverifiable`, never `bounced`. Getting this backwards
  writes a permanent suppression for a real founder on the strength of our own
  firewall.
- **A `250` on a catch-all domain is not a verification.** Enforced by
  ordering, not by intent: the catch-all probe runs first and a positive
  result stops the candidate probes entirely.
- **An accept at an opaque provider is not a verification.** Google Workspace
  and Microsoft 365 answer identically for a real mailbox and a nonexistent
  one, so `providers.Provider.rcpt_is_informative` gates the promotion to
  `inferred` regardless of what the server said.
- **A role box is never a person's address.** `names.is_role_local` runs over
  every discovered address, so a `security@` out of a `security.txt` is stored
  against the domain and never promoted to a founder.
"""

from __future__ import annotations

import dataclasses
import hashlib
from datetime import UTC, datetime
from typing import Any, Final, cast

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.emails import discover, dnsq, names, patterns, providers, smtp_probe

# ── the six statuses of record (migration 0001's CHECK) ────────────────
CONFIRMED: Final = "confirmed"
INFERRED: Final = "inferred"
GUESSED: Final = "guessed"
UNVERIFIABLE: Final = "unverifiable"
SUPPRESSED: Final = "suppressed"
BOUNCED: Final = "bounced"

STATUSES: Final[tuple[str, ...]] = (
    CONFIRMED, INFERRED, GUESSED, UNVERIFIABLE, SUPPRESSED, BOUNCED,
)

#: Statuses the send path may act on. `docs/04`'s table in the product's own
#: terms: a confirmation and a positive server signal are sendable, a guess is
#: sendable only with the risk shown in the UI, and the rest are not.
#:
#: This constant is advisory here and authoritative nowhere: the control is
#: `assert_sendable()` in M8's send path (`§7.9`), and duplicating the decision
#: in two places is how the weaker copy ends up being the one consulted.
SENDABLE: Final[frozenset[str]] = frozenset({CONFIRMED, INFERRED})

#: The six statuses ordered by **how useful the address is to send to**, best
#: first. Used to collapse a founder's several candidates into the one outcome
#: that describes them, so "how many founders did we reach" is answerable.
#:
#: This is deliberately *not* the order the `ON CONFLICT` clause in `_UPSERT`
#: resolves a collision with, and the two must not be conflated. That one
#: answers "which of two observations of the same address do we believe", where
#: `bounced` wins everything because it is the only signal from a real delivery
#: attempt and `suppressed` is absorbing. This one answers "how far up the
#: ladder did this person get", where a bounce is the second-worst outcome
#: there is. A single ordering serving both questions would have to put
#: `bounced` first, and the exit report would then describe a founder whose
#: only address hard-bounced as the best-resolved founder in the cohort.
BEST_FIRST: Final[tuple[str, ...]] = (
    CONFIRMED, INFERRED, GUESSED, UNVERIFIABLE, BOUNCED, SUPPRESSED,
)

#: Confidence per status, as the stored `email_candidate.confidence`.
#:
#: Not probabilities — the schema wants a `REAL` in `[0, 1]` and this is a
#: ranking aid for the review surface. `guessed` deliberately carries no fixed
#: value: it is the domain posterior for that pattern, so two guesses at one
#: domain are ordered by this domain's own evidence rather than by a constant
#: that says nothing.
CONFIDENCE: Final[dict[str, float]] = {
    CONFIRMED: 0.97,
    INFERRED: 0.85,
    UNVERIFIABLE: 0.30,
    SUPPRESSED: 0.0,
    BOUNCED: 0.0,
}

#: Stage labels, so a per-founder outcome says how far the ladder got. A run
#: that reports only statuses cannot tell "no MX" from "we never looked".
STAGE_SUPPRESSED: Final = "suppressed"
#: The ladder stopped before any `RCPT TO`, on a provider where a `RCPT TO`
#: would have been informative — i.e. the run was told not to probe. Named for
#: what happened rather than for where it happened: `docs/21`'s port 25 is
#: blocked everywhere this runs, so this is the stage most of a no-probe run
#: ends at and the one a reader must not confuse with `provider_opaque`, where
#: probing would have told us nothing anyway.
STAGE_NOT_PROBED: Final = "not_probed"
#: The MX lookup neither answered nor proved the domain dead — a timeout or a
#: resolver error. Its own stage, because it was `STAGE_DISCOVERY` for one
#: build and the first measured run then reported "4 founders ended at
#: discovery" for four domains whose DNS had simply timed out. A stage name is
#: read by somebody deciding what to fix, and those two findings have nothing
#: to do with each other: one is "we found an artefact", the other is "ask the
#: resolver again".
STAGE_DNS_INCONCLUSIVE: Final = "dns_inconclusive"
STAGE_NO_NAME: Final = "unparseable_name"
STAGE_NO_MX: Final = "no_mx"
STAGE_PROVIDER_OPAQUE: Final = "provider_opaque"
STAGE_UNREACHABLE: Final = "smtp_unreachable"
STAGE_CATCH_ALL: Final = "catch_all"
STAGE_PROBED: Final = "probed"


def sha256_address(address: str) -> str:
    """`email_candidate.address_sha256` / `suppression.address_sha256`.

    Over the casefolded address, because suppression is an identity check and
    `Arjun@Zyro.in` must not evade an opt-out recorded for `arjun@zyro.in`.
    """
    return hashlib.sha256(str(address).strip().casefold().encode()).hexdigest()


@dataclasses.dataclass(frozen=True, slots=True)
class CandidateVerdict:
    """One address, its status, and every rung that touched it."""

    address: str
    status: str
    pattern: str | None
    confidence: float
    found_via: str
    evidence_url: str | None = None
    evidence_excerpt: str = ""
    mx_ok: bool | None = None
    domain_catch_all: bool | None = None
    rcpt_code: int | None = None
    rcpt_outcome: str | None = None
    note: str = ""
    person_hint: str | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class Verdict:
    """The waterfall's result for one person at one domain."""

    name: str
    domain: str
    stage: str
    provider: providers.Provider
    candidates: tuple[CandidateVerdict, ...] = ()
    mx_hosts: tuple[str, ...] = ()
    catch_all: bool | None = None
    smtp_reachable: bool | None = None
    collapse_note: str = ""
    note: str = ""

    @property
    def best(self) -> CandidateVerdict | None:
        """The strongest candidate, by status rank then confidence."""
        order = {CONFIRMED: 0, INFERRED: 1, GUESSED: 2, UNVERIFIABLE: 3, BOUNCED: 4, SUPPRESSED: 5}
        if not self.candidates:
            return None
        return sorted(
            self.candidates, key=lambda c: (order.get(c.status, 9), -c.confidence)
        )[0]

    @property
    def status(self) -> str:
        """The founder-level status: the best any candidate reached."""
        best = self.best
        return best.status if best else UNVERIFIABLE


# ════════════════════════════════════════════════════════════════════════
# Step 0 — suppression, which outranks everything below it
# ════════════════════════════════════════════════════════════════════════


def is_suppressed(session: Session, address: str) -> bool:
    """Whether this address or its whole domain is suppressed.

    `suppression` takes an address hash **or** a domain (Appendix B note 3),
    and both are checked in one statement. The domain form is `docs/11`'s
    company-level opt-out: a founder may ask that nobody at their company be
    contacted, and honouring that one address at a time would be honouring it
    badly.
    """
    addr = str(address).strip().casefold()
    domain = addr.rsplit("@", 1)[1] if "@" in addr else ""
    row = session.execute(
        text(
            "SELECT 1 FROM suppression "
            " WHERE address_sha256 = :h OR (domain IS NOT NULL AND domain = :d) "
            " LIMIT 1"
        ),
        {"h": sha256_address(addr), "d": domain},
    ).first()
    return row is not None


# ════════════════════════════════════════════════════════════════════════
# The ladder
# ════════════════════════════════════════════════════════════════════════


def run(
    session: Session,
    *,
    display_name: str,
    domain: str,
    observations: list[discover.Observation] | None = None,
    dns: dnsq.MailDns | None = None,
    prober: smtp_probe.SmtpProber | None = None,
    probe_smtp: bool = True,
) -> Verdict:
    """Run the full ladder for one person at one domain.

    `observations` are passed in rather than collected here: discovery is
    per-*company* and expensive (`docs/21` Source B reads one org's events for
    every founder at it), so the caller collects once and fans out. A caller
    that passes none gets steps 2–6, which is the correct behaviour for a
    founder at a company with no public artefacts.
    """
    name = names.parse(display_name)
    dom = str(domain or "").strip().casefold().lstrip("@")
    resolver = dns or dnsq.MailDns()

    if name is None:
        return Verdict(
            name=str(display_name), domain=dom, stage=STAGE_NO_NAME,
            provider=providers.UNKNOWN,
            note=f"{display_name!r} did not parse as a person's name",
        )

    # ── Step 1: artefacts first. A confirmation makes the rest cheaper. ──
    found: list[CandidateVerdict] = []
    confirmed_patterns: list[str] = []
    for obs in observations or []:
        if not _same_company(obs.domain, dom):
            continue  # an address at another domain is not this company's
        status = CONFIRMED if obs.confirms else UNVERIFIABLE
        if is_suppressed(session, obs.address):
            status = SUPPRESSED
        pattern = patterns.infer_pattern(name, obs.address) if obs.confirms else None
        if status == CONFIRMED and pattern:
            confirmed_patterns.append(pattern)
        found.append(
            CandidateVerdict(
                address=obs.address,
                status=status,
                pattern=pattern,
                confidence=CONFIDENCE.get(status, 0.3),
                found_via=obs.found_via,
                evidence_url=obs.evidence_url,
                evidence_excerpt=obs.evidence_excerpt,
                person_hint=obs.person_hint,
                note="role address: recorded against the domain, not the person"
                if obs.is_role
                else "",
            )
        )

    # ── Step 2: candidates, narrowed by this domain's own history ──
    prior = patterns.load_prior(session, dom)
    generated = names.expand(name, dom)
    narrowed, collapse_note = patterns.collapse(generated, prior)
    ranked = patterns.rank(narrowed, prior)

    # ── Step 3: DNS. No MX ends the domain, and costs nothing to learn. ──
    mail = resolver.lookup(dom) if dom else dnsq.DomainMail(domain=dom, outcome=dnsq.ERROR)
    provider = providers.classify(list(mail.mx_hosts), domain=dom)

    if not mail.can_receive:
        # `docs/04` step 3: discard every pattern guess for the domain. The
        # artefact observations are kept — an address found in a commit is
        # evidence that it once worked, and a domain that has since dropped
        # its MX does not retract the commit.
        return Verdict(
            name=display_name, domain=dom,
            stage=STAGE_NO_MX if mail.is_terminal else STAGE_DNS_INCONCLUSIVE,
            provider=provider, candidates=tuple(found), mx_hosts=(),
            collapse_note=collapse_note,
            note=(
                "no MX: the domain cannot receive mail, so every pattern guess was discarded"
                if mail.is_terminal
                else f"MX lookup inconclusive ({mail.outcome}); guesses withheld rather than"
                " recorded against an unresolved domain"
            ),
        )

    # ── Steps 4–6: the only rungs that touch a mail server ──
    probe: smtp_probe.DomainProbe | None = None
    addresses = [c.address for c, _ in ranked]
    if probe_smtp and addresses:
        probe = (prober or smtp_probe.SmtpProber()).probe(dom, mail.mx_hosts, addresses)

    stage = STAGE_PROBED
    if probe is None:
        stage = STAGE_PROVIDER_OPAQUE if not provider.rcpt_is_informative else STAGE_NOT_PROBED
    elif not probe.reachable:
        stage = STAGE_UNREACHABLE
    elif probe.catch_all:
        stage = STAGE_CATCH_ALL
    elif not provider.rcpt_is_informative:
        stage = STAGE_PROVIDER_OPAQUE

    for candidate, weight in ranked:
        status, note = _adjudicate(candidate, weight, provider, probe)
        if is_suppressed(session, candidate.address):
            status, note = SUPPRESSED, "address or domain is in the global suppression table"
        rcpt = probe.for_address(candidate.address) if probe else None
        found.append(
            CandidateVerdict(
                address=candidate.address,
                status=status,
                pattern=candidate.pattern,
                confidence=(
                    round(min(max(weight, 0.0), 1.0), 4)
                    if status == GUESSED
                    else CONFIDENCE.get(status, 0.3)
                ),
                found_via=discover.PATTERN,
                mx_ok=True,
                domain_catch_all=probe.catch_all if probe else None,
                rcpt_code=rcpt.code if rcpt else None,
                rcpt_outcome=rcpt.outcome if rcpt else None,
                note=note,
            )
        )

    return Verdict(
        name=display_name, domain=dom, stage=stage, provider=provider,
        candidates=tuple(found), mx_hosts=mail.mx_hosts,
        catch_all=probe.catch_all if probe else None,
        smtp_reachable=probe.reachable if probe else None,
        collapse_note=collapse_note,
        note=probe.note if probe else "SMTP stage skipped by the caller",
    )


def _same_company(address_domain: str, company_domain: str) -> bool:
    """Whether an address's domain belongs to this company.

    Exact match, or the **same second-level label under a different TLD** —
    `puneet.agrawal@bolna.dev` for a company whose site is `bolna.ai`.

    This is not a convenience. It is the measured majority case: a startup
    buys the `.ai` or `.in` for the product and the `.dev` or `.io` for the
    engineering org, and the address in a commit is at the engineering one.
    The first live run of `collect_github` returned exactly one address, at a
    sibling TLD, so a strict equality check would have discarded the whole
    yield of `docs/21`'s highest-value source.

    It stays narrow deliberately: the label must match exactly, so
    `bolna.dev` is accepted for `bolna.ai` while `bolnacorp.dev` is not. The
    observation also only reaches here from a GitHub org that corroborated
    *this* domain, or from the company's own origin, so the label match is a
    second check rather than the only one.
    """
    left, right = str(address_domain).casefold(), str(company_domain).casefold()
    if not left or not right:
        return False
    if left == right:
        return True
    return left.split(".")[0] == right.split(".")[0]


def _adjudicate(
    candidate: names.Candidate,
    weight: float,
    provider: providers.Provider,
    probe: smtp_probe.DomainProbe | None,
) -> tuple[str, str]:
    """One generated candidate's status, given what the rungs established.

    Every branch that declines to promote says why in its note, because the
    review surface shows the reason and "unverifiable" with no explanation is
    indistinguishable from a bug.
    """
    if probe is None:
        return GUESSED, "pattern plus live MX; SMTP stage not run"
    if not probe.reachable:
        # `docs/21` point 3. Our firewall, not their mailbox.
        return UNVERIFIABLE, f"could not reach port 25 ({probe.note or 'no route'})"
    if probe.catch_all is True:
        return UNVERIFIABLE, "domain accepts every address; an accept here carries no information"
    if probe.catch_all is None:
        return UNVERIFIABLE, f"catch-all question unresolved: {probe.note or 'no verdict'}"

    result = probe.for_address(candidate.address)
    if result is None:
        return GUESSED, "not probed: per-domain RCPT budget was spent on higher-ranked patterns"
    if result.outcome == smtp_probe.ACCEPT:
        if not provider.rcpt_is_informative:
            return (
                UNVERIFIABLE,
                f"accepted, but {provider.label} answers identically for any address",
            )
        return INFERRED, f"{provider.label} accepted this mailbox and rejects nonsense ones"
    if result.outcome == smtp_probe.REJECT:
        return BOUNCED, f"rejected: {result.code} {result.message}"[:200]
    if result.outcome == smtp_probe.GREYLIST:
        return GUESSED, f"greylisted ({result.code}); no verdict in this pass"
    if result.outcome == smtp_probe.BLOCKED:
        return UNVERIFIABLE, f"the server refused us, not the mailbox: {result.message}"[:200]
    _ = weight
    return UNVERIFIABLE, f"no usable signal: {result.outcome}"


# ════════════════════════════════════════════════════════════════════════
# Persistence
# ════════════════════════════════════════════════════════════════════════

_UPSERT = text(
    """
    INSERT INTO email_candidate (
        person_id, address, address_sha256, pattern, status, confidence,
        mx_ok, domain_catch_all, found_via, evidence_url, last_checked_at
    ) VALUES (
        CAST(:person_id AS uuid), :address, :sha, :pattern, :status, :confidence,
        :mx_ok, :catch_all, :found_via, :evidence_url, now()
    )
    ON CONFLICT (person_id, address_sha256) DO UPDATE SET
        status           = CASE
            -- An opt-out is never overwritten by a later rung (§11.5).
            WHEN email_candidate.status = 'suppressed' THEN 'suppressed'
            -- A confirmation is an observation of an artefact; a later probe
            -- that cannot adjudicate must not demote it. The artefact does
            -- not stop existing because a mail server went quiet.
            WHEN email_candidate.status = 'confirmed'
                 AND EXCLUDED.status <> 'bounced' THEN 'confirmed'
            -- "We looked at an artefact and could not tell" outranks "we
            -- never looked". Measured: eleven artefact-derived
            -- `unverifiable` rows per run were being rewritten to `guessed`
            -- by the pattern generator proposing the same address a moment
            -- later, so the committed distribution under-reported the one
            -- status that records a *failed check* rather than no check.
            WHEN email_candidate.status = 'unverifiable'
                 AND EXCLUDED.status = 'guessed' THEN 'unverifiable'
            ELSE EXCLUDED.status END,
        -- Confidence follows the status that survives, not the row that
        -- arrived. This was the one column the CASE above did not protect,
        -- and the consequence was visible in the first traced confirmation:
        -- `ishan@cardboard.ai` kept `status = confirmed` and took the
        -- confidence of the pattern guess that collided with it, 0.33. On a
        -- review surface ordered by confidence that sorts a confirmed address
        -- below a guess, which is the exact opposite of what the column is
        -- for. The values come from `CONFIDENCE` as bound parameters rather
        -- than as SQL literals, so there is one source of truth for them.
        confidence       = CASE
            WHEN email_candidate.status = 'suppressed' THEN :conf_suppressed
            WHEN email_candidate.status = 'confirmed'
                 AND EXCLUDED.status <> 'bounced' THEN :conf_confirmed
            WHEN email_candidate.status = 'unverifiable'
                 AND EXCLUDED.status = 'guessed' THEN email_candidate.confidence
            ELSE EXCLUDED.confidence END,
        pattern          = COALESCE(email_candidate.pattern, EXCLUDED.pattern),
        mx_ok            = COALESCE(EXCLUDED.mx_ok, email_candidate.mx_ok),
        domain_catch_all = COALESCE(EXCLUDED.domain_catch_all,
                                    email_candidate.domain_catch_all),
        -- Same rule as `status`: whichever row's status survives keeps its
        -- provenance. A surviving `unverifiable` that took the incoming
        -- `pattern` as its `found_via` would claim it came from a generator
        -- when it came from an artefact, and `trace` reads this column.
        found_via        = CASE
            WHEN email_candidate.status IN ('confirmed', 'suppressed')
                 THEN email_candidate.found_via
            WHEN email_candidate.status = 'unverifiable'
                 AND EXCLUDED.status = 'guessed' THEN email_candidate.found_via
            ELSE EXCLUDED.found_via END,
        evidence_url     = COALESCE(email_candidate.evidence_url, EXCLUDED.evidence_url),
        last_checked_at  = now(),
        bounced_at       = CASE WHEN EXCLUDED.status = 'bounced'
                                THEN now() ELSE email_candidate.bounced_at END
    RETURNING id
    """
)


def persist(session: Session, person_id: str, verdict: Verdict) -> dict[str, int]:
    """Write a verdict's candidates to `email_candidate`, idempotently.

    Three properties the `ON CONFLICT` clause above exists for, each of them a
    bug this stage would otherwise have:

    1. **Re-running the waterfall must not downgrade what it learned.** The
       ladder is replayable by design (`§7.12`), and a second pass on a day
       when port 25 is blocked would otherwise rewrite every `confirmed`
       address as `unverifiable` — losing the evidence and, worse, losing it
       silently.
    2. **A `bounced` verdict always wins**, including over `confirmed`. A hard
       bounce is the only signal in the system that comes from a real delivery
       attempt, so it outranks an artefact: an address that was in a commit in
       2023 and bounces today is not a usable address.
    3. **`suppressed` is absorbing.** Nothing moves a row out of it, because
       the row left the verification question behind when a person opted out.

    `confidence` follows whichever status survives, and the `ON CONFLICT`
    clause says why at length: it is the column that was left unprotected
    while `status`, `found_via` and `evidence_url` were all guarded, and a
    confirmed address wearing a guess's confidence sorts below the guesses.
    """
    counts: dict[str, int] = {}
    for candidate in verdict.candidates:
        # The database refuses `confirmed` with no `evidence_url`
        # (`ck_email_candidate_confirmed_needs_evidence`). Rather than let the
        # insert fail, a confirmation that lost its URL is demoted here with
        # the reason visible — M2's exit test is tracing one back, and an
        # untraceable confirmation is exactly what the constraint is for.
        status = candidate.status
        if status == CONFIRMED and not candidate.evidence_url:
            status = GUESSED
        session.execute(
            _UPSERT,
            {
                "person_id": person_id,
                "address": candidate.address,
                "sha": sha256_address(candidate.address),
                "pattern": candidate.pattern,
                "status": status,
                "confidence": float(min(max(candidate.confidence, 0.0), 1.0)),
                "mx_ok": candidate.mx_ok,
                "catch_all": candidate.domain_catch_all,
                "found_via": candidate.found_via,
                "evidence_url": candidate.evidence_url,
                "conf_confirmed": CONFIDENCE[CONFIRMED],
                "conf_suppressed": CONFIDENCE[SUPPRESSED],
            },
        )
        counts[status] = counts.get(status, 0) + 1

        # The feedback loop, both directions (`docs/04` §the feedback loop).
        if status == CONFIRMED and candidate.pattern:
            patterns.observe(session, verdict.domain, candidate.pattern, weight=1.0)
        elif status == INFERRED and candidate.pattern:
            # Half weight: a server's accept is weaker evidence than an
            # artefact, and weighting them equally would let a chatty
            # non-catch-all domain outvote a commit.
            patterns.observe(session, verdict.domain, candidate.pattern, weight=0.5)
        elif status == BOUNCED and candidate.pattern:
            patterns.observe_bounce(session, candidate.address, candidate.pattern)
    return counts


def suppress(session: Session, address: str, reason: str) -> None:
    """Write the global suppression row and demote the candidate.

    `reason` is constrained by the migration to
    `unsubscribe|bounce|complaint|erasure|manual`.
    """
    session.execute(
        text(
            """
            INSERT INTO suppression (address_sha256, reason)
            VALUES (:h, :r) ON CONFLICT DO NOTHING
            """
        ),
        {"h": sha256_address(address), "r": reason},
    )
    session.execute(
        text(
            "UPDATE email_candidate SET status = 'suppressed', confidence = 0 "
            " WHERE address_sha256 = :h"
        ),
        {"h": sha256_address(address)},
    )


def record_hard_bounce(session: Session, address: str) -> None:
    """`docs/04`'s feedback loop, all three steps, in the specified order.

    > 1. `email_candidate.status -> invalid`, address written to `suppression`
    > 2. the `(pattern, domain_provider)` pair gets a negative observation
    > 3. the row joins the verifier's eval set

    Step 3 is `eval/results/`, produced by `tools.m2`, and needs nothing here
    beyond the row being correct.
    """
    row = session.execute(
        text("SELECT pattern FROM email_candidate WHERE address_sha256 = :h LIMIT 1"),
        {"h": sha256_address(address)},
    ).first()
    pattern = row[0] if row else None
    session.execute(
        text(
            "UPDATE email_candidate SET status = 'bounced', confidence = 0, "
            " bounced_at = now() WHERE address_sha256 = :h"
        ),
        {"h": sha256_address(address)},
    )
    patterns.observe_bounce(session, address, pattern)
    session.execute(
        text(
            "INSERT INTO suppression (address_sha256, reason) VALUES (:h, 'bounce') "
            " ON CONFLICT DO NOTHING"
        ),
        {"h": sha256_address(address)},
    )


def distribution(session: Session) -> dict[str, int]:
    """The six-status distribution — M2's exit artefact, from the ledger.

    Every status in `STATUSES` is present, including the zeroes. A breakdown
    that omits its empty buckets reads as though they were never possible.
    """
    rows = session.execute(
        text("SELECT status, count(*) FROM email_candidate GROUP BY status")
    ).all()
    out = dict.fromkeys(STATUSES, 0)
    for status, count in rows:
        # `count` is `object` to the stubs — a `Row` column has no declared
        # type — and `count(*)` is an integer in every database this runs on.
        out[str(status)] = int(cast("int", count))
    return out


def by_provider(session: Session, resolver: dnsq.MailDns | None = None) -> dict[str, Any]:
    """The distribution broken down by mail provider, as the exit test asks.

    The provider is recomputed from DNS rather than stored on the candidate,
    which is deliberate: `email_candidate` has no provider column in Appendix
    B, and adding one would store a fact that changes without the row changing
    — a domain migrating from Zoho to Google Workspace would leave every
    candidate claiming the old provider forever. Recomputing costs one cached
    MX lookup per domain (`dnsq.MailDns` caches for the run).
    """
    rows = session.execute(
        text(
            "SELECT split_part(address, '@', 2) AS domain, status, count(*) "
            " FROM email_candidate GROUP BY 1, 2"
        )
    ).all()
    resolver = resolver or dnsq.MailDns()
    out: dict[str, dict[str, int]] = {}
    for domain, status, count in rows:
        mail = resolver.lookup(str(domain))
        provider = providers.classify(list(mail.mx_hosts), domain=str(domain))
        bucket = out.setdefault(provider.id, dict.fromkeys(STATUSES, 0))
        bucket[str(status)] = bucket.get(str(status), 0) + int(cast("int", count))
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "by_provider": out,
        "totals": distribution(session),
    }
