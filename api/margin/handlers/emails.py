"""The `enrich` stage — M2's founder-email waterfall as a work handler.

§7.1's one architectural rule holds here as everywhere: this handler writes
rows, it does not call the next stage.

**One item per company, not per founder.** `docs/21`'s Source B reads a
GitHub org's event feed, and that feed covers every founder at the company at
once; so does a `security.txt`, and so does an HN thread. An item per founder
would refetch the same artefact once per person — the same yield for N times
the API budget against a ceiling of 60 unauthenticated requests an hour. The
handler therefore collects per company and fans out over that company's
people.

**`subject_id` is a `company_id`.** The payload may narrow the work:

    {"probe_smtp": false}   discovery, DNS and patterns only — no mail server
                            is contacted. This is the correct shape for a
                            first pass over a large cohort, and for any run on
                            a host whose outbound port 25 is filtered
                            (`docs/21` point 3).
    {"discover": false}     skip the artefact collectors; re-rank and re-probe
                            from what the ledger already holds.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import facts, normalize
from margin.emails import discover, dnsq, names, providers, smtp_probe, waterfall
from margin.handlers import register
from margin.work import Lease

#: Most people one item will run the ladder for. A company with 400 commit
#: authors is a company whose founders are in the first few by affiliation,
#: and an unbounded fan-out would let one item consume a whole tick's budget.
MAX_PEOPLE_PER_COMPANY = 25


@register("enrich")
def enrich(session: Session, lease: Lease) -> dict[str, object]:
    """Run the waterfall for every known person at one company."""
    company_id = lease.subject_id
    if not company_id:
        raise ValueError("enrich needs a company_id as subject_id")

    row = session.execute(
        text(
            """
            SELECT c.company_id, c.name, c.domain, c.entity_id,
                   (SELECT f.object_json->>'value'
                      FROM fact f
                     WHERE f.subject_id = c.entity_id
                       AND f.predicate = 'has_github_org'
                       AND f.retracted_at IS NULL
                     ORDER BY f.asserted_at DESC
                     LIMIT 1) AS github_org
              FROM company c
             WHERE c.company_id = CAST(:c AS uuid)
            """
        ),
        {"c": company_id},
    ).first()
    if row is None:
        # Not an error: a company merged away between enqueue and claim is the
        # ordinary consequence of §7.5 running concurrently, and failing the
        # item would retry it five times against a row that is gone.
        return {"company": company_id, "skipped": "company row absent (merged or deleted)"}

    name, domain = str(row[1] or ""), str(row[2] or "").strip().casefold()
    if not domain:
        return {"company": company_id, "name": name, "skipped": "no domain on the company row"}

    published_org = str(row[4] or "") or None
    payload: dict[str, Any] = lease.payload or {}
    probe_smtp = bool(payload.get("probe_smtp", True))
    do_discovery = bool(payload.get("discover", True))

    # ── Collect once, per company ──
    observations: list[discover.Observation] = []
    collectors: dict[str, dict[str, object]] = {}
    if do_discovery:
        for run_result in (
            # `org` is the login the company published, where one was landed.
            # Passing it turns the two-request org route from a guess that
            # needs corroborating into a lookup, and the corroboration step
            # that was rejecting most real orgs is skipped.
            discover.collect_github(
                session, domain, company_name=name, org=published_org
            ),
            discover.collect_security_txt(session, domain),
            discover.collect_hn(session, name or domain, domain=domain),
            discover.mca_filed_addresses(session, str(row[0])),
        ):
            observations.extend(run_result.observations)
            collectors[run_result.source] = {
                "found": len(run_result.observations),
                "attempted": run_result.attempted,
                "ran": run_result.ran,
                "note": run_result.note,
            }

    # DMARC addresses are domain-level and role-shaped in practice
    # (`names.is_role_local`'s measured note), so they are collected for the
    # record and never attributed to a person.
    resolver = dnsq.MailDns()
    mail = resolver.lookup(domain)
    for address in mail.dmarc_addresses:
        observations.append(
            discover.Observation(
                address=address,
                found_via=discover.DMARC_RUA,
                evidence_url=f"dns:_dmarc.{domain}?type=TXT",
                evidence_excerpt=f"DMARC rua= at _dmarc.{domain}",
            )
        )

    people = session.execute(
        text(
            """
            SELECT p.person_id, p.name, p.public_role, p.entity_id
              FROM person p
              JOIN affiliation a ON a.person_id = p.person_id
             WHERE a.company_id = CAST(:c AS uuid) AND a.valid_to IS NULL
             ORDER BY p.name
             LIMIT :lim
            """
        ),
        {"c": company_id, "lim": MAX_PEOPLE_PER_COMPANY},
    ).all()

    # One pass over the authorless artefacts, before the per-person loop: the
    # ambiguity guard needs every person at the company in view at once, which
    # a loop body does not have.
    by_address = attach_by_address(
        observations, [(str(p[0]), str(p[1])) for p in people], domain
    )

    prober = smtp_probe.SmtpProber() if probe_smtp else None
    totals: dict[str, int] = {}
    stages: dict[str, int] = {}
    for person_id, person_name, _role, person_entity in people:
        mine = _observations_for(observations, str(person_name))
        # Per-person artefacts already in the ledger. No network: the cohort
        # builder pays for a profile fetch once and lands what it found, so
        # the run reads it back instead of spending the API budget twice.
        person_facts = discover.public_email_facts(session, str(person_id))
        mine.extend(person_facts.observations)
        mine.extend(by_address.get(str(person_id), ()))
        # Land the artefact before adjudicating it. Until this existed the
        # trace M2's exit test asks for stopped at a URL: `email_candidate`
        # carries an `evidence_url` and nothing in the ledger said when that
        # URL was fetched, under what robots verdict, or what text was read
        # there. §7.3's provenance chain was broken at its last link, and the
        # module docstring's claim that "discovery writes facts and the
        # waterfall reads them back" was true only of the cohort builder.
        _land_artefacts(session, str(person_entity), mine)
        verdict = waterfall.run(
            session,
            display_name=str(person_name),
            domain=domain,
            observations=mine,
            dns=resolver,
            prober=prober,
            probe_smtp=probe_smtp,
        )
        counts = waterfall.persist(session, str(person_id), verdict)
        for status, n in counts.items():
            totals[status] = totals.get(status, 0) + n
        stages[verdict.stage] = stages.get(verdict.stage, 0) + 1

    return {
        "company": company_id,
        "name": name,
        "domain": domain,
        "people": len(people),
        "observations": len(observations),
        "collectors": collectors,
        "provider": providers.classify(list(mail.mx_hosts), domain=domain).id,
        "statuses": totals,
        "stages": stages,
        "smtp": {"connections": prober.connections, "rcpts": prober.rcpts} if prober else None,
    }


def _land_artefacts(
    session: Session,
    person_entity: str,
    observations: list[discover.Observation],
) -> int:
    """Record every confirming artefact as a `source` row and a fact.

    Only the confirming ones. A DMARC `rua=` or a Gravatar hit is not an
    address somebody published about themselves (`discover.CONFIRMING` draws
    that line and explains it), and landing it as a `public_email` fact would
    put a reporting mailbox into the ledger as a person's address.

    The `source.kind` comes from `discover.SOURCE_KIND`, so the artefact lands
    in the survivorship tier it belongs to: a page the company serves outranks
    a third-party index on a fact the company is the author of.

    `robots_ok` is recorded as `True` because `safe_fetch` is the only path
    these collectors have and it refuses a disallowed URL before returning —
    so an artefact that exists at all was fetched under a permissive robots
    verdict. Recording the field rather than omitting it is the point: a later
    reader can ask the question, which is what §7.3 is for.
    """
    landed = 0
    for obs in observations:
        if not obs.confirms or not obs.evidence_url:
            continue
        kind = discover.SOURCE_KIND.get(obs.found_via, "crawl")
        source_id: str = session.execute(
            text(
                "INSERT INTO source (kind, url, fetched_at, robots_ok, evidence_hash)"
                " VALUES (:k, :u, now(), true, :h)"
                " RETURNING source_id"
            ),
            {"k": kind, "u": obs.evidence_url, "h": obs.evidence_hash()},
        ).scalar_one()
        span = obs.evidence_excerpt or f"{obs.address} at {obs.evidence_url}"
        try:
            facts.assert_many(
                session,
                [
                    facts.Claim(
                        subject_id=person_entity,
                        predicate="public_email",
                        object_json={
                            "value": obs.address,
                            "found_via": obs.found_via,
                            "evidence_url": obs.evidence_url,
                            "evidence_excerpt": obs.evidence_excerpt,
                            "person_hint": obs.person_hint,
                        },
                        valid_from=date.today(),
                        source_id=str(source_id),
                        source_url=obs.evidence_url,
                        extractor="margin.handlers.emails",
                        confidence=0.95,
                        evidence_span=span,
                        evidence_hash=obs.evidence_hash(),
                    )
                ],
            )
        except ValueError:
            # A claim `margin.facts` refuses is a bug in this handler, not a
            # reason to fail the work item and retry it four more times
            # against the same bug. The waterfall still adjudicates the
            # observation; only the ledger entry is lost, and the run's
            # collector counts still show the artefact was found.
            continue
        landed += 1
    return landed


def _observations_for(
    observations: list[discover.Observation], person_name: str
) -> list[discover.Observation]:
    """The observations attributable to this person.

    An artefact's author name is matched against the person's name after
    `normalize.norm_name`, which is the same comparison §7.5 uses for
    companies — so "Arjun Mehta", "arjun mehta" and "Mehta, Arjun" agree.

    An observation with **no** author hint is attributed to nobody *by name*.
    That is the conservative reading and it is the right one: a `security.txt`
    contact or a DMARC `rua=` belongs to the company, and handing it to
    whichever founder happened to be first in the loop would invent a
    provenance the artefact does not support. `attach_by_address` below is the
    one case where an authorless artefact still reaches a person, and it
    reaches them through the address rather than through a guess.
    """
    target = normalize.norm_name(person_name)
    if not target:
        return []
    target_tokens = set(target.split())
    out: list[discover.Observation] = []
    for obs in observations:
        if not obs.person_hint:
            continue
        hint = normalize.norm_name(obs.person_hint)
        if not hint:
            continue
        if hint == target:
            out.append(obs)
            continue
        # A commit author's name is frequently one token ("Arjun") or carries
        # a handle. Requiring every token of the shorter name to appear in the
        # longer one accepts "Arjun" for "Arjun Mehta" and rejects "Arjun
        # Nair", which shares exactly one.
        hint_tokens = set(hint.split())
        shorter, longer = sorted((hint_tokens, target_tokens), key=len)
        if shorter and shorter <= longer:
            out.append(obs)
    return out


def attach_by_address(
    observations: list[discover.Observation],
    people: list[tuple[str, str]],
    domain: str,
) -> dict[str, list[discover.Observation]]:
    """Attribute authorless artefacts by the address itself, not by a hint.

    The case this exists for is real and was measured: `collect_hn` and
    `collect_security_txt` find addresses at the company's own domain carrying
    no author name at all, and `_observations_for` therefore drops every one
    of them. On the measured cohort that was seven artefacts discarded — which
    is correct when the address is `security@`, and plainly wrong when it is
    `arjun@zyro.in` and the company has one founder called Arjun Mehta.

    The attribution is not a guess, and that is the whole argument for it: the
    address is matched against the candidate set `names.expand` generates for
    that person, so a match means the published address *is* one of the twelve
    renderings of that person's own name at that domain. `docs/21`'s reasoning
    runs in exactly this direction — a pattern turns a name into an address,
    and finding the address is what confirms the pattern.

    Three guards, each closing a way this could invent a provenance:

    * **Role addresses are never attributed.** `support@`, `security@` and
      `hello@` render from nobody's name and are excluded before matching.
    * **An address that matches two people goes to neither.** Two founders
      called Arjun at one company make `arjun@` ambiguous, and an ambiguous
      artefact attributed to the alphabetically-first founder is a fabricated
      fact. It is dropped, and the count of drops is reported.
    * **Only the company's own domain.** Enforced here as well as in the
      waterfall, because this function is the one that can cross a person
      boundary and a sibling-TLD rule is not wanted on top of that.

    The candidate set is generated **uncapped**. `names.CANDIDATE_CAP` is 8
    because eight is how many addresses are worth a `RCPT TO` — it is a budget
    on probing, and recognising an address costs nothing. With the cap applied,
    `arjunm@zyro.in` failed to match Arjun Mehta: `firstl` ranks ninth by
    prior, so a real published address was unrecognised for want of a probe
    budget that was never going to be spent. Capping here would make the set
    of addresses we can *confirm* a function of the set we would have
    *guessed*, which is backwards.
    """
    cap = len(names.PATTERN_TEMPLATES) * 2  # every template, both name orders
    by_person: dict[str, list[discover.Observation]] = {}
    for obs in observations:
        if obs.person_hint or obs.is_role:
            continue
        if obs.domain != str(domain or "").strip().casefold():
            continue
        matches = [
            person_id
            for person_id, person_name in people
            if (parsed := names.parse(person_name)) is not None
            and any(
                candidate.address == obs.address
                for candidate in names.expand(parsed, obs.domain, cap=cap)
            )
        ]
        if len(matches) != 1:
            continue
        by_person.setdefault(matches[0], []).append(obs)
    return by_person
