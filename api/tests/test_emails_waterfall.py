"""M2 — the ladder end to end, the posterior, and the `enrich` handler.

These run against the real Postgres (conftest's discipline: "fake the network,
never the database"), because the properties under test are database
properties — the `CHECK` that refuses an untraceable confirmation, the
`ON CONFLICT` that stops a replay downgrading what the ladder learned, and the
upsert that lets two workers count observations at one domain without a lock.

The network is faked at both seams: `dnsq.DictResolver` answers DNS from a
dict, and a prober built from a prepared `DomainProbe` answers SMTP without a
socket. The fake-server tests in `test_emails_ladder.py` cover the client
itself; what is tested here is what the waterfall *concludes*.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.emails import discover, dnsq, names, patterns, providers, smtp_probe, waterfall

# ════════════════════════════════════════════════════════════════════════
# Fixtures
# ════════════════════════════════════════════════════════════════════════


@pytest.fixture
def make_company(session: Session) -> Callable[..., str]:
    def _make(name: str = "Zyro Labs", domain: str = "zyro.in") -> str:
        entity = session.execute(
            text(
                "INSERT INTO entity (kind, canonical_name) VALUES ('company', :n) "
                "RETURNING entity_id"
            ),
            {"n": name},
        ).one()[0]
        company = session.execute(
            text(
                "INSERT INTO company (entity_id, name, domain, sector) "
                "VALUES (CAST(:e AS uuid), :n, :d, 'devtools.data') "
                "RETURNING company_id"
            ),
            {"e": entity, "n": name, "d": domain or None},
        ).one()[0]
        session.commit()
        return str(company)

    return _make


@pytest.fixture
def make_person(session: Session) -> Callable[..., str]:
    def _make(
        name: str = "Arjun Mehta", company_id: str | None = None, role: str = "founder"
    ) -> str:
        entity = session.execute(
            text(
                "INSERT INTO entity (kind, canonical_name) VALUES ('person', :n) "
                "RETURNING entity_id"
            ),
            {"n": name},
        ).one()[0]
        person = session.execute(
            text(
                "INSERT INTO person (entity_id, name, public_role) "
                "VALUES (CAST(:e AS uuid), :n, :r) RETURNING person_id"
            ),
            {"e": entity, "n": name, "r": role},
        ).one()[0]
        if company_id:
            session.execute(
                text(
                    "INSERT INTO affiliation (person_id, company_id, role, valid_from) "
                    "VALUES (CAST(:p AS uuid), CAST(:c AS uuid), :r, now())"
                ),
                {"p": person, "c": company_id, "r": role},
            )
        session.commit()
        return str(person)

    return _make


def _resolver(
    domain: str = "zyro.in", mx: str = "mx.zoho.in", dmarc: str | None = None
) -> dnsq.MailDns:
    answers: dict[tuple[str, str], tuple[str, list[str]]] = {
        (domain, "MX"): (dnsq.OK, [f"10 {mx}."]),
        (domain, "TXT"): (dnsq.OK, ['"v=spf1 include:zoho.in -all"']),
        (f"_dmarc.{domain}", "TXT"): (
            dnsq.OK,
            [f'"v=DMARC1; p=none; rua=mailto:{dmarc}"'] if dmarc else ['"v=DMARC1; p=none"'],
        ),
    }
    return dnsq.MailDns(dnsq.DictResolver(answers))


class _FixedProber:
    """A prober that returns a prepared `DomainProbe`, without a socket."""

    def __init__(self, probe: smtp_probe.DomainProbe) -> None:
        self._probe = probe
        self.connections = 0
        self.rcpts = 0

    def probe(self, *_a: object, **_k: object) -> smtp_probe.DomainProbe:
        self.connections += 1
        return self._probe


def _probe(
    *,
    catch_all: bool | None = False,
    reachable: bool = True,
    results: tuple[smtp_probe.RcptResult, ...] = (),
    note: str = "",
) -> smtp_probe.DomainProbe:
    return smtp_probe.DomainProbe(
        domain="zyro.in",
        mx_host="mx.zoho.in",
        catch_all=catch_all,
        reachable=reachable,
        results=results,
        note=note,
    )


def _accept(address: str) -> smtp_probe.RcptResult:
    return smtp_probe.RcptResult(
        address=address, outcome=smtp_probe.ACCEPT, code=250, message="Ok"
    )


def _reject(address: str) -> smtp_probe.RcptResult:
    return smtp_probe.RcptResult(
        address=address, outcome=smtp_probe.REJECT, code=550, message="5.1.1 User unknown"
    )


def _commit_observation(
    address: str = "arjun@zyro.in", sha: str = "a" * 40, hint: str = "Arjun Mehta"
) -> discover.Observation:
    return discover.Observation(
        address=address,
        found_via=discover.GIT_COMMIT,
        evidence_url=f"https://github.com/zyro/api/commit/{sha}",
        evidence_excerpt=f"commit {sha[:12]} authored by {hint} <{address}>",
        person_hint=hint,
    )


# ════════════════════════════════════════════════════════════════════════
# Status assignment — the six, and what each one refuses to conclude
# ════════════════════════════════════════════════════════════════════════


def test_an_artefact_yields_confirmed_with_its_evidence(session: Session) -> None:
    """M2's exit test in miniature: the status carries the URL it came from."""
    verdict = waterfall.run(
        session,
        display_name="Arjun Mehta",
        domain="zyro.in",
        observations=[_commit_observation()],
        dns=_resolver(),
        prober=_FixedProber(_probe()),
    )
    best = verdict.best
    assert best is not None
    assert best.status == waterfall.CONFIRMED
    assert best.address == "arjun@zyro.in"
    assert best.evidence_url is not None and best.evidence_url.endswith("a" * 40)
    assert best.found_via == discover.GIT_COMMIT
    assert best.pattern == "first", "a confirmation also labels the domain's shape"


def test_an_accept_on_a_usable_provider_is_inferred(session: Session) -> None:
    verdict = waterfall.run(
        session,
        display_name="Arjun Mehta",
        domain="zyro.in",
        dns=_resolver(),
        prober=_FixedProber(_probe(results=(_accept("arjun@zyro.in"),))),
    )
    hit = next(c for c in verdict.candidates if c.address == "arjun@zyro.in")
    assert hit.status == waterfall.INFERRED
    assert hit.rcpt_code == 250
    assert verdict.provider.id == "zoho"


def test_an_accept_on_an_opaque_provider_is_not_a_verification(session: Session) -> None:
    """The measured headline: Google Workspace answers identically for a real
    mailbox and a nonexistent one, so a 250 there cannot promote anything."""
    verdict = waterfall.run(
        session,
        display_name="Arjun Mehta",
        domain="zyro.in",
        dns=_resolver(mx="aspmx.l.google.com"),
        prober=_FixedProber(_probe(results=(_accept("arjun@zyro.in"),))),
    )
    hit = next(c for c in verdict.candidates if c.address == "arjun@zyro.in")
    assert verdict.provider.id == "google_workspace"
    assert hit.status == waterfall.UNVERIFIABLE
    assert "identically" in hit.note


def test_a_reject_is_bounced(session: Session) -> None:
    verdict = waterfall.run(
        session,
        display_name="Arjun Mehta",
        domain="zyro.in",
        dns=_resolver(),
        prober=_FixedProber(_probe(results=(_reject("arjun@zyro.in"),))),
    )
    hit = next(c for c in verdict.candidates if c.address == "arjun@zyro.in")
    assert hit.status == waterfall.BOUNCED
    assert "550" in hit.note


def test_a_catch_all_domain_cannot_verify_anything(session: Session) -> None:
    verdict = waterfall.run(
        session,
        display_name="Arjun Mehta",
        domain="zyro.in",
        dns=_resolver(),
        prober=_FixedProber(_probe(catch_all=True)),
    )
    assert verdict.stage == waterfall.STAGE_CATCH_ALL
    assert {c.status for c in verdict.candidates} == {waterfall.UNVERIFIABLE}
    assert all("carries no information" in c.note for c in verdict.candidates)


def test_a_blocked_port_25_is_never_recorded_as_a_bounce(session: Session) -> None:
    """`docs/21` point 3, and the measured condition on the run host. Getting
    this backwards suppresses a real founder on the strength of our firewall."""
    verdict = waterfall.run(
        session,
        display_name="Arjun Mehta",
        domain="zyro.in",
        dns=_resolver(),
        prober=_FixedProber(_probe(catch_all=None, reachable=False, note="TimeoutError")),
    )
    assert verdict.stage == waterfall.STAGE_UNREACHABLE
    statuses = {c.status for c in verdict.candidates}
    assert statuses == {waterfall.UNVERIFIABLE}
    assert waterfall.BOUNCED not in statuses
    assert all("port 25" in c.note for c in verdict.candidates)


def test_no_mx_discards_every_pattern_guess(session: Session) -> None:
    """`docs/04` step 3. The cheapest disposal in the system."""
    resolver = dnsq.MailDns(dnsq.DictResolver({("dead.in", "MX"): (dnsq.NXDOMAIN, [])}))
    verdict = waterfall.run(
        session,
        display_name="Arjun Mehta",
        domain="dead.in",
        dns=resolver,
        prober=_FixedProber(_probe()),
    )
    assert verdict.stage == waterfall.STAGE_NO_MX
    assert verdict.candidates == ()
    assert verdict.provider.id == "none"


def test_no_mx_keeps_an_artefact_observation(session: Session) -> None:
    """A domain that has since dropped its MX does not retract the commit."""
    resolver = dnsq.MailDns(dnsq.DictResolver({("dead.in", "MX"): (dnsq.NXDOMAIN, [])}))
    verdict = waterfall.run(
        session,
        display_name="Arjun Mehta",
        domain="dead.in",
        observations=[_commit_observation(address="arjun@dead.in", sha="b" * 40)],
        dns=resolver,
        prober=_FixedProber(_probe()),
    )
    assert [c.status for c in verdict.candidates] == [waterfall.CONFIRMED]


def test_a_greylist_leaves_the_candidate_a_guess(session: Session) -> None:
    greylisted = smtp_probe.RcptResult(
        address="arjun@zyro.in", outcome=smtp_probe.GREYLIST, code=450, message="try later"
    )
    verdict = waterfall.run(
        session,
        display_name="Arjun Mehta",
        domain="zyro.in",
        dns=_resolver(),
        prober=_FixedProber(_probe(results=(greylisted,))),
    )
    hit = next(c for c in verdict.candidates if c.address == "arjun@zyro.in")
    assert hit.status == waterfall.GUESSED


def test_being_refused_by_the_server_is_not_a_mailbox_verdict(session: Session) -> None:
    blocked = smtp_probe.RcptResult(
        address="arjun@zyro.in",
        outcome=smtp_probe.BLOCKED,
        code=421,
        message="4.7.0 too many connections",
    )
    verdict = waterfall.run(
        session,
        display_name="Arjun Mehta",
        domain="zyro.in",
        dns=_resolver(),
        prober=_FixedProber(_probe(results=(blocked,))),
    )
    hit = next(c for c in verdict.candidates if c.address == "arjun@zyro.in")
    assert hit.status == waterfall.UNVERIFIABLE
    assert "refused us, not the mailbox" in hit.note


def test_skipping_smtp_leaves_guesses_not_failures(session: Session) -> None:
    verdict = waterfall.run(
        session, display_name="Arjun Mehta", domain="zyro.in", dns=_resolver(), probe_smtp=False
    )
    assert {c.status for c in verdict.candidates} == {waterfall.GUESSED}
    assert all(c.mx_ok for c in verdict.candidates)


def test_a_role_address_is_never_a_persons_address(session: Session) -> None:
    """A `security@` out of a `security.txt` is the domain's, not a founder's."""
    verdict = waterfall.run(
        session,
        display_name="Arjun Mehta",
        domain="zyro.in",
        observations=[
            discover.Observation(
                address="security@zyro.in",
                found_via=discover.SECURITY_TXT,
                evidence_url="https://zyro.in/.well-known/security.txt",
            )
        ],
        dns=_resolver(),
        prober=_FixedProber(_probe()),
    )
    role = next(c for c in verdict.candidates if c.address == "security@zyro.in")
    assert role.status != waterfall.CONFIRMED
    assert "role address" in role.note


def test_an_unparseable_name_stops_before_dns(session: Session) -> None:
    verdict = waterfall.run(
        session, display_name="Founders", domain="zyro.in", dns=_resolver()
    )
    assert verdict.stage == waterfall.STAGE_NO_NAME
    assert verdict.candidates == ()


def test_an_observation_at_another_domain_is_not_this_companys(session: Session) -> None:
    verdict = waterfall.run(
        session,
        display_name="Arjun Mehta",
        domain="zyro.in",
        observations=[_commit_observation(address="arjun@gmail.com", sha="c" * 40)],
        dns=_resolver(),
        probe_smtp=False,
    )
    assert all(c.address != "arjun@gmail.com" for c in verdict.candidates)


# ════════════════════════════════════════════════════════════════════════
# Suppression — step 0, and absorbing
# ════════════════════════════════════════════════════════════════════════


def test_suppression_outranks_the_whole_ladder(session: Session) -> None:
    session.execute(
        text("INSERT INTO suppression (address_sha256, reason) VALUES (:h, 'unsubscribe')"),
        {"h": waterfall.sha256_address("arjun@zyro.in")},
    )
    session.commit()
    verdict = waterfall.run(
        session,
        display_name="Arjun Mehta",
        domain="zyro.in",
        dns=_resolver(),
        prober=_FixedProber(_probe(results=(_accept("arjun@zyro.in"),))),
    )
    hit = next(c for c in verdict.candidates if c.address == "arjun@zyro.in")
    assert hit.status == waterfall.SUPPRESSED


def test_suppression_is_case_insensitive(session: Session) -> None:
    """`Arjun@Zyro.in` must not evade an opt-out recorded for the lower form."""
    session.execute(
        text("INSERT INTO suppression (address_sha256, reason) VALUES (:h, 'unsubscribe')"),
        {"h": waterfall.sha256_address("arjun@zyro.in")},
    )
    session.commit()
    assert waterfall.is_suppressed(session, "ARJUN@ZYRO.IN") is True


def test_a_domain_suppression_covers_everyone_at_it(session: Session) -> None:
    """`docs/11`'s company-level opt-out: honouring it one address at a time
    would be honouring it badly."""
    session.execute(
        text("INSERT INTO suppression (domain, reason) VALUES ('zyro.in', 'manual')")
    )
    session.commit()
    assert waterfall.is_suppressed(session, "anyone@zyro.in") is True
    assert waterfall.is_suppressed(session, "anyone@other.in") is False


def test_suppress_demotes_an_existing_candidate(
    session: Session, make_company: Callable[..., str], make_person: Callable[..., str]
) -> None:
    company = make_company()
    person = make_person(company_id=company)
    verdict = waterfall.run(
        session, display_name="Arjun Mehta", domain="zyro.in", dns=_resolver(), probe_smtp=False
    )
    waterfall.persist(session, person, verdict)
    session.commit()
    waterfall.suppress(session, "arjun@zyro.in", "unsubscribe")
    session.commit()
    status = session.execute(
        text("SELECT status FROM email_candidate WHERE address = 'arjun@zyro.in'")
    ).scalar_one()
    assert status == waterfall.SUPPRESSED


# ════════════════════════════════════════════════════════════════════════
# Persistence — replay must not lose what the ladder learned
# ════════════════════════════════════════════════════════════════════════


def test_persist_is_idempotent(
    session: Session, make_company: Callable[..., str], make_person: Callable[..., str]
) -> None:
    company = make_company()
    person = make_person(company_id=company)
    verdict = waterfall.run(
        session, display_name="Arjun Mehta", domain="zyro.in", dns=_resolver(), probe_smtp=False
    )
    waterfall.persist(session, person, verdict)
    session.commit()
    first = session.execute(text("SELECT count(*) FROM email_candidate")).scalar_one()
    waterfall.persist(session, person, verdict)
    session.commit()
    assert session.execute(text("SELECT count(*) FROM email_candidate")).scalar_one() == first


def test_a_replay_on_a_bad_day_does_not_downgrade_a_confirmation(
    session: Session, make_company: Callable[..., str], make_person: Callable[..., str]
) -> None:
    """The bug the `ON CONFLICT` clause exists for: a second pass with port 25
    blocked would otherwise rewrite every confirmation as `unverifiable`,
    losing the evidence silently."""
    company = make_company()
    person = make_person(company_id=company)
    confirmed = waterfall.run(
        session,
        display_name="Arjun Mehta",
        domain="zyro.in",
        observations=[_commit_observation(sha="d" * 40)],
        dns=_resolver(),
        probe_smtp=False,
    )
    waterfall.persist(session, person, confirmed)
    session.commit()

    blocked = waterfall.run(
        session,
        display_name="Arjun Mehta",
        domain="zyro.in",
        dns=_resolver(),
        prober=_FixedProber(_probe(catch_all=None, reachable=False, note="TimeoutError")),
    )
    waterfall.persist(session, person, blocked)
    session.commit()

    row = session.execute(
        text(
            "SELECT status, evidence_url, found_via FROM email_candidate "
            " WHERE address = 'arjun@zyro.in'"
        )
    ).one()
    assert row[0] == waterfall.CONFIRMED
    assert row[1].endswith("d" * 40)
    assert row[2] == discover.GIT_COMMIT


def test_a_hard_bounce_outranks_even_a_confirmation(
    session: Session, make_company: Callable[..., str], make_person: Callable[..., str]
) -> None:
    """An address that was in a commit in 2023 and bounces today is not a
    usable address."""
    company = make_company()
    person = make_person(company_id=company)
    confirmed = waterfall.run(
        session,
        display_name="Arjun Mehta",
        domain="zyro.in",
        observations=[_commit_observation(sha="e" * 40)],
        dns=_resolver(),
        probe_smtp=False,
    )
    waterfall.persist(session, person, confirmed)
    session.commit()
    waterfall.record_hard_bounce(session, "arjun@zyro.in")
    session.commit()
    row = session.execute(
        text("SELECT status, bounced_at FROM email_candidate WHERE address = 'arjun@zyro.in'")
    ).one()
    assert row[0] == waterfall.BOUNCED
    assert row[1] is not None
    # And the loop's third write: the address is suppressed.
    assert waterfall.is_suppressed(session, "arjun@zyro.in") is True


def test_the_database_refuses_an_untraceable_confirmation(
    session: Session, make_company: Callable[..., str], make_person: Callable[..., str]
) -> None:
    """M2's exit test is tracing a confirmation back to its artefact, so a
    confirmation with no URL is demoted rather than stored."""
    company = make_company()
    person = make_person(company_id=company)
    verdict = waterfall.Verdict(
        name="Arjun Mehta",
        domain="zyro.in",
        stage=waterfall.STAGE_NOT_PROBED,
        provider=providers.UNKNOWN,
        candidates=(
            waterfall.CandidateVerdict(
                address="arjun@zyro.in",
                status=waterfall.CONFIRMED,
                pattern="first",
                confidence=0.97,
                found_via=discover.GIT_COMMIT,
                evidence_url=None,
            ),
        ),
    )
    counts = waterfall.persist(session, person, verdict)
    session.commit()
    assert counts == {waterfall.GUESSED: 1}
    status = session.execute(
        text("SELECT status FROM email_candidate WHERE address = 'arjun@zyro.in'")
    ).scalar_one()
    assert status == waterfall.GUESSED


def test_the_database_refuses_a_seventh_status(
    session: Session, make_company: Callable[..., str], make_person: Callable[..., str]
) -> None:
    """The `CHECK` is the schema of record for the six, which is how the
    conflict with `docs/04`'s five was resolved."""
    from sqlalchemy.exc import IntegrityError

    company = make_company()
    person = make_person(company_id=company)
    with pytest.raises(IntegrityError):
        session.execute(
            text(
                "INSERT INTO email_candidate (person_id, address, address_sha256, status,"
                " confidence, found_via) VALUES (CAST(:p AS uuid), 'x@y.in', :h, 'verified',"
                " 0.5, 'pattern')"
            ),
            {"p": person, "h": waterfall.sha256_address("x@y.in")},
        )
    session.rollback()


# ════════════════════════════════════════════════════════════════════════
# The posterior and the feedback loop
# ════════════════════════════════════════════════════════════════════════


def test_a_confirmation_teaches_the_domain_its_shape(
    session: Session, make_company: Callable[..., str], make_person: Callable[..., str]
) -> None:
    company = make_company()
    person = make_person(name="Arjun Mehta", company_id=company)
    verdict = waterfall.run(
        session,
        display_name="Arjun Mehta",
        domain="zyro.in",
        observations=[_commit_observation(address="a.mehta@zyro.in", sha="f" * 40)],
        dns=_resolver(),
        probe_smtp=False,
    )
    waterfall.persist(session, person, verdict)
    session.commit()
    prior = patterns.load_prior(session, "zyro.in")
    assert prior.observations.get("f.last", 0) == pytest.approx(1.0)


def test_one_confirmed_address_collapses_the_domain(
    session: Session, make_company: Callable[..., str], make_person: Callable[..., str]
) -> None:
    """`docs/21`: "One confirmed `arjun@zyro.in` turns twelve guesses for the
    CTO into one." The saving is in `RCPT`s not sent."""
    company = make_company()
    arjun = make_person(name="Arjun Mehta", company_id=company)
    confirmed = waterfall.run(
        session,
        display_name="Arjun Mehta",
        domain="zyro.in",
        observations=[_commit_observation(address="a.mehta@zyro.in", sha="1" * 40)],
        dns=_resolver(),
        probe_smtp=False,
    )
    waterfall.persist(session, arjun, confirmed)
    session.commit()

    parsed = names.parse("Priya Nair")
    assert parsed is not None
    before = len(names.expand(parsed, "zyro.in"))

    second = waterfall.run(
        session, display_name="Priya Nair", domain="zyro.in", dns=_resolver(), probe_smtp=False
    )
    assert len(second.candidates) == 1 < before
    assert second.candidates[0].address == "p.nair@zyro.in"
    assert "collapsed" in second.collapse_note


def test_a_hard_bounce_decrements_the_pattern(session: Session) -> None:
    """`docs/04`'s loop: "the `(pattern, domain_provider)` pair gets a
    negative observation". A bounce is a label."""
    patterns.observe(session, "zyro.in", "f.last", weight=1.0)
    session.commit()
    patterns.observe_bounce(session, "a.mehta@zyro.in", "f.last")
    session.commit()
    prior = patterns.load_prior(session, "zyro.in")
    assert prior.bounces["f.last"] == 1
    assert prior.observations.get("f.last", 0.0) < 0, "the net observation must go negative"
    weights = patterns.posterior(prior)
    assert weights["f.last"] < weights["first"]


def test_a_bounce_does_not_blind_a_domain_permanently(session: Session) -> None:
    """A greylist misread as a bounce once must not remove a pattern for
    good, so the posterior has a floor rather than a zero."""
    patterns.observe_bounce(session, "a.mehta@zyro.in", "f.last")
    session.commit()
    weights = patterns.posterior(patterns.load_prior(session, "zyro.in"))
    assert weights["f.last"] >= patterns.MIN_POSTERIOR
    assert sum(weights.values()) == pytest.approx(1.0)


def test_observations_at_one_domain_accumulate_without_a_lock(session: Session) -> None:
    """The upsert adds rather than overwrites: two workers confirming
    addresses at one domain in the same tick must both be counted."""
    patterns.observe(session, "zyro.in", "first", weight=1.0)
    patterns.observe(session, "zyro.in", "first", weight=1.0)
    session.commit()
    assert patterns.load_prior(session, "zyro.in").observations["first"] == pytest.approx(2.0)


def test_a_role_box_never_teaches_the_pattern_model(session: Session) -> None:
    """Otherwise a `hello@` that accepted would teach the model that founders
    are called "hello"."""
    patterns.observe(session, "zyro.in", "role:hello", weight=1.0)
    session.commit()
    assert patterns.load_prior(session, "zyro.in").observations == {}


def test_an_ambiguous_address_teaches_nothing() -> None:
    """On an initial-as-surname name two templates render identically, and
    crediting one arbitrarily would teach a convention the evidence does not
    distinguish."""
    parsed = names.parse("Venkatesh R")
    assert parsed is not None
    assert patterns.infer_pattern(parsed, "venkatesh.r@zyro.in") is None


def test_infer_pattern_never_credits_the_wrong_template() -> None:
    parsed = names.parse("Arjun Mehta")
    assert parsed is not None
    for candidate in names.expand(parsed, "zyro.in", cap=99):
        if candidate.transliterated or candidate.reversed_order:
            continue
        inferred = patterns.infer_pattern(parsed, candidate.address)
        assert inferred in (candidate.pattern, None)


def test_infer_pattern_rejects_an_address_no_template_produces() -> None:
    parsed = names.parse("Arjun Mehta")
    assert parsed is not None
    assert patterns.infer_pattern(parsed, "zzz@zyro.in") is None


# ════════════════════════════════════════════════════════════════════════
# The reporting artefacts M2's exit test asks for
# ════════════════════════════════════════════════════════════════════════


def test_the_distribution_reports_every_status_including_the_zeroes(
    session: Session, make_company: Callable[..., str], make_person: Callable[..., str]
) -> None:
    company = make_company()
    person = make_person(company_id=company)
    verdict = waterfall.run(
        session, display_name="Arjun Mehta", domain="zyro.in", dns=_resolver(), probe_smtp=False
    )
    waterfall.persist(session, person, verdict)
    session.commit()
    distribution = waterfall.distribution(session)
    assert set(distribution) == set(waterfall.STATUSES)
    assert distribution[waterfall.GUESSED] > 0
    assert distribution[waterfall.BOUNCED] == 0


def test_the_breakdown_is_by_provider(
    session: Session, make_company: Callable[..., str], make_person: Callable[..., str]
) -> None:
    """The exit test asks for the distribution "broken down by mail provider",
    and the provider is recomputed from DNS rather than stored on the row."""
    company = make_company()
    person = make_person(company_id=company)
    verdict = waterfall.run(
        session, display_name="Arjun Mehta", domain="zyro.in", dns=_resolver(), probe_smtp=False
    )
    waterfall.persist(session, person, verdict)
    session.commit()
    report = waterfall.by_provider(session, _resolver())
    assert "zoho" in report["by_provider"]
    assert report["by_provider"]["zoho"][waterfall.GUESSED] > 0
    assert report["totals"] == waterfall.distribution(session)


# ════════════════════════════════════════════════════════════════════════
# The handler
# ════════════════════════════════════════════════════════════════════════


def test_enrich_runs_the_cohort_for_one_company(
    session: Session,
    make_company: Callable[..., str],
    make_person: Callable[..., str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from margin import handlers
    from margin.handlers import emails as emails_handler
    from margin.work import Lease

    company = make_company()
    make_person(name="Arjun Mehta", company_id=company)
    make_person(name="Priya Nair", company_id=company)

    # The collectors are the network; the handler's own fan-out is what is
    # under test. One artefact, attributed by name to one of the two founders.
    monkeypatch.setattr(
        emails_handler.discover,
        "collect_github",
        lambda *_a, **_k: discover.CollectorRun(
            source=discover.GIT_COMMIT,
            observations=(_commit_observation(sha="9" * 40),),
            attempted=2,
        ),
    )
    for name in ("collect_security_txt", "collect_hn"):
        monkeypatch.setattr(
            emails_handler.discover,
            name,
            lambda *_a, **_k: discover.CollectorRun(source="x", attempted=1),
        )
    monkeypatch.setattr(
        emails_handler.discover,
        "mca_filed_addresses",
        lambda *_a, **_k: discover.CollectorRun(source=discover.MCA_FILING, attempted=1),
    )
    # Built *before* patching: `_resolver` calls `dnsq.MailDns` itself, so
    # patching first makes the factory recurse into its own replacement.
    fixed_resolver = _resolver()
    monkeypatch.setattr(emails_handler.dnsq, "MailDns", lambda *_a, **_k: fixed_resolver)

    summary = handlers.handler_for("enrich")(
        session,
        Lease(
            work_id=1,
            kind="enrich",
            subject_id=company,
            user_id=None,
            priority=4,
            payload={"probe_smtp": False},
            attempts=1,
        ),
    )
    session.commit()

    assert summary["people"] == 2
    assert summary["provider"] == "zoho"
    assert summary["statuses"][waterfall.CONFIRMED] == 1
    assert summary["statuses"][waterfall.GUESSED] >= 1
    rows = session.execute(
        text("SELECT address, status FROM email_candidate ORDER BY address")
    ).all()
    addresses = {r[0]: r[1] for r in rows}
    assert addresses["arjun@zyro.in"] == waterfall.CONFIRMED
    # The confirmation taught the domain `{first}@`, so the second founder's
    # twelve candidates collapsed to that one shape.
    assert addresses.get("priya@zyro.in") == waterfall.GUESSED


def test_enrich_is_not_user_scoped(session: Session) -> None:
    """`email_candidate` is shared corpus (§11.1), so a per-user `enrich`
    would probe one founder's mailbox once per user."""
    from margin import work

    assert "enrich" not in work.USER_SCOPED
    assert work.enqueue(session, "enrich", subject_id=str(uuid.uuid4())) is not None


def test_enrich_tolerates_a_company_that_merged_away(session: Session) -> None:
    """§7.5 runs concurrently, so a subject can vanish between enqueue and
    claim. Failing would retry five times against a row that is gone."""
    from margin import handlers
    from margin.work import Lease

    summary = handlers.handler_for("enrich")(
        session,
        Lease(
            work_id=1,
            kind="enrich",
            subject_id=str(uuid.uuid4()),
            user_id=None,
            priority=4,
            payload={},
            attempts=1,
        ),
    )
    assert "skipped" in summary


def test_enrich_needs_a_subject(session: Session) -> None:
    from margin import handlers
    from margin.work import Lease

    with pytest.raises(ValueError, match="company_id"):
        handlers.handler_for("enrich")(
            session,
            Lease(
                work_id=1,
                kind="enrich",
                subject_id=None,
                user_id=None,
                priority=4,
                payload={},
                attempts=1,
            ),
        )


def test_enrich_skips_a_company_with_no_domain(
    session: Session, make_company: Callable[..., str]
) -> None:
    from margin import handlers
    from margin.work import Lease

    company = make_company(name="No Domain Labs", domain="")
    summary = handlers.handler_for("enrich")(
        session,
        Lease(
            work_id=1,
            kind="enrich",
            subject_id=company,
            user_id=None,
            priority=4,
            payload={},
            attempts=1,
        ),
    )
    assert summary["skipped"] == "no domain on the company row"


def test_an_observation_with_no_author_is_attributed_to_nobody() -> None:
    """A `security.txt` contact belongs to the company; handing it to
    whichever founder was first in the loop would invent a provenance."""
    from margin.handlers.emails import _observations_for

    anonymous = discover.Observation(
        address="security@zyro.in",
        found_via=discover.SECURITY_TXT,
        evidence_url="https://zyro.in/.well-known/security.txt",
    )
    assert _observations_for([anonymous], "Arjun Mehta") == []


@pytest.mark.parametrize(
    ("hint", "person", "matches"),
    [
        ("Arjun Mehta", "Arjun Mehta", True),
        ("arjun mehta", "Arjun Mehta", True),
        ("Mehta, Arjun", "Arjun Mehta", True),
        ("Arjun", "Arjun Mehta", True),
        ("Arjun Nair", "Arjun Mehta", False),
        ("Priya Nair", "Arjun Mehta", False),
    ],
)
def test_author_names_are_matched_the_way_entity_resolution_matches(
    hint: str, person: str, matches: bool
) -> None:
    from margin.handlers.emails import _observations_for

    observation = _commit_observation(address="x@zyro.in", sha="0" * 40, hint=hint)
    assert bool(_observations_for([observation], person)) is matches
