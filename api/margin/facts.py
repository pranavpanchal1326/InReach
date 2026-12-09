"""The fact ledger — §7.3.

Every claim this system is allowed to make passes through this module, and the
module's job is to make four properties true by construction rather than by
convention:

1. **`fact_id` is the content hash.** `sha256(predicate | subject | object |
   source_url)`, exactly as §7.3 specifies — the *URL*, not the `source_id`,
   because a weekly re-fetch creates a new `source` row for the same URL and
   re-ingesting the same claim from it must be a no-op. With the hash over the
   URL, `ON CONFLICT DO NOTHING` makes ingestion idempotent for free, which is
   what lets §7.11 retry anything safely.
2. **Nothing is updated except `retracted_at`.** A changed claim is a
   retraction plus a new assertion. There is therefore no `update_fact` in this
   module, and `retract` is the only statement in the codebase that writes to
   an existing `fact` row.
3. **Every fact carries its evidence.** `evidence_span` and `evidence_hash` are
   `NOT NULL` in the schema and non-empty here. §7.3's "must not degrade" note
   is the whole product: a fact without the exact text it came from cannot be
   bound to a sentence, and an unbound sentence cannot be sent.
4. **Disagreement is resolved per predicate and recorded.** §7.3's
   `survivorship_rule` is a table, not a global precedence list, because the
   registrar is authoritative about an incorporation date and the company is
   authoritative about what it sells. `resolve_conflicts` is the one place that
   reads it.

**Why survivorship is set-based SQL and not a Python loop.** M1 asserts facts
for 150,000 companies. A per-row read-compare-write would be 600,000 round
trips, and the conflict rate on a first import is zero — there is nothing to
conflict with. So assertion is a bulk insert that ignores conflicts, and
survivorship is a separate pass that touches only the `(subject, predicate)`
groups that actually have more than one live fact. On a first import that pass
finds nothing and costs one index scan; on a weekly refresh it finds exactly
the companies whose world changed.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from collections.abc import Iterable, Sequence
from datetime import date
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import db

#: Predicates where exactly one live fact may exist, so two live values are a
#: contradiction and survivorship has something to decide.
#:
#: The complement — `MULTI_VALUED` below — is not an oversight in the rule
#: table: `survivorship_rule` still carries a row for every predicate, because
#: a predicate with no row is a predicate nobody decided about. What differs is
#: whether a second live value is a *conflict*. A company in the news twice is
#: not a company contradicting itself.
SINGLE_VALUED: Final[frozenset[str]] = frozenset(
    {
        "registered_as",
        "incorporated_on",
        "principal_activity",
        "registered_in_state",
        "registered_office",
        "registered_email_domain",
        "dpiit_recognised",
        "has_status",
        "authorised_capital",
        "paidup_capital",
        "last_filed_annual_return",
        "team_size",
        "is_hiring",
        "has_website",
        "describes_itself_as",
        "focus_sector",
        "located_in",
        "yc_batch",
        # ── M2 ────────────────────────────────────────────────────────────
        # A person has one GitHub account per login, and the login is the
        # account: two live values for one person means the resolver merged
        # two people, which is why this is single-valued rather than a set.
        "github_login",
        # The role a person declares in their own profile text. Single-valued
        # because it is a claim about *now*; a founder who becomes a CTO has a
        # newer claim, not a second one.
        "declares_role",
        # The GitHub organisation a company published, as distinct from one
        # `discover.github_org_guesses` derived from the domain. The whole
        # value of the predicate is that it carries no guess, so a second live
        # value means two publishers disagree and somebody should look.
        "has_github_org",
    }
)

MULTI_VALUED: Final[frozenset[str]] = frozenset(
    {
        "employs",
        "raised_round",
        "in_the_news",
        "has_open_role",
        "uses_technology",
        "operates_in",
        # ── M2 ────────────────────────────────────────────────────────────
        # Multi-valued on purpose: `docs/21`'s premise is that a founder's
        # address is published in more than one place, and the waterfall wants
        # every artefact it can corroborate against, not the single survivor
        # of a precedence fight. Two addresses for one person is normal (a
        # personal one on a commit, a work one on a profile) and neither is
        # evidence against the other.
        "public_email",
        # The address a company filed with the registrar. Multi-valued because
        # a company may have filed more than once, and an older filing is
        # history rather than a contradiction.
        "registered_email",
        # `person` -> the company whose repository they have commits in. Not
        # `employs`: a commit is evidence of a contribution, not of a payroll.
        "commits_to",
        # ── M9 ────────────────────────────────────────────────────────────
        # `person` -> the person who referred them, from a reply (§11.4).
        #
        # **This is the first predicate in the vocabulary whose source is not
        # the public web**, and it is in the ledger for a structural reason
        # rather than a tidy one: §11.4 ends the referral chain with "a draft
        # whose warrant is the referral itself", and §7.9's gates will not pass
        # a sentence that is not bound to a `fact` row. A warrant outside the
        # ledger cannot be bound, and an unbound sentence cannot be sent.
        #
        # Multi-valued: two people may refer the same person, and the second is
        # corroboration rather than a contradiction. Its survivorship rule is
        # `most_recent` (migration 0010), which carries no tier order — and
        # `first_party` is deliberately absent from `SOURCE_TIER` below, so it
        # falls to `UNKNOWN_TIER` and can never outrank a mapped source on a
        # predicate they both touch.
        "was_referred_by",
    }
)

#: The vocabulary, stated once. An extractor that emits anything else is a bug,
#: and `assert_many` raises rather than writing it: a predicate with no
#: survivorship rule cannot be resolved later, and a typo'd predicate is
#: invisible in every query that looks for the correct spelling.
PREDICATES: Final[frozenset[str]] = SINGLE_VALUED | MULTI_VALUED

#: `source.kind` -> the survivorship tier it belongs to. §7.3's example tier
#: order is `{company_site, registry, press, aggregator}`, so these are the
#: four names `survivorship_rule.tier_order` may contain.
SOURCE_TIER: Final[dict[str, str]] = {
    "bulk_csv": "registry",
    "bulk_zip": "registry",
    # A registrar's own API. Distinct from `json_api` because this table maps
    # *authority*, and the rest of it maps authority by proxy for transport —
    # which holds right up to the point where two sources share a transport and
    # not an authority. MCA master data and the YC index are both JSON over
    # HTTPS; one is the register and one is a list someone else keeps. Filing
    # MCA as `json_api` tiered the register as `aggregator`, and since
    # `incorporated_on`, `registered_as` and `principal_activity` are all
    # `highest_tier` with registry first, the register could not outrank an
    # aggregator on any of them. The transport was deciding the authority.
    "registry_api": "registry",
    "json_api": "aggregator",
    "rest_api": "aggregator",
    "rss": "press",
    "crawl": "company_site",
    "operator_file": "registry",
}

#: Tier used for a `source.kind` nobody mapped. Last in every tier order, so an
#: unmapped source can never outrank a mapped one — the failure mode of a
#: missing map entry is "this source does not win", not "this source wins".
UNKNOWN_TIER: Final = "unknown"

#: The tier ranking used when a rule declares no `tier_order` of its own.
#:
#: `most_recent` rules carry no tier order, because recency is what they rank
#: on — but recency ties. Two sources that assert different values with the
#: same `valid_from`, read in the same tick, are equally recent, and before
#: this constant existed the winner was then decided by `fact_id`: a hash of
#: the claim's own bytes. That is deterministic for fixed inputs and arbitrary
#: in every sense that matters, and it is exactly the "silent overwrite" §7.3
#: forbids — the value that survived carried no reason for surviving.
#:
#: This was not a hypothetical. `has_status` is a `most_recent` predicate and
#: three adapters emit it at two different tiers (DPIIT at `registry`, MCA and
#: YC at `aggregator`), so the tie is reachable from real data. It surfaced as
#: a test that passed or failed with the random seed, because the subject's
#: `uuid4` feeds the hash the tiebreak was reading.
DEFAULT_TIER_ORDER: Final[tuple[str, ...]] = (
    "registry",
    "company_site",
    "aggregator",
    "press",
    UNKNOWN_TIER,
)


def canonical_object(obj: Any) -> str:
    """The exact bytes that go into the content hash.

    Sorted keys, no insignificant whitespace, non-ASCII preserved. A hash over
    `json.dumps` with default settings would change when a dict's insertion
    order changed, which would make the same claim hash differently on two runs
    and silently duplicate every fact.
    """
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def fact_id(predicate: str, subject_id: str, obj: Any, source_url: str) -> str:
    """§7.3's content address, verbatim: sha256 of the four parts."""
    h = hashlib.sha256()
    for part in (predicate, subject_id, canonical_object(obj), source_url):
        h.update(part.encode("utf-8"))
        h.update(b"\x1f")  # a separator, so ("ab","c") and ("a","bc") differ
    return h.hexdigest()


@dataclasses.dataclass(frozen=True, slots=True)
class Claim:
    """One fact, before it has a row.

    `source_url` is carried separately from `source_id` because the content
    address is over the URL (§7.3) while the foreign key is to the fetch. Both
    are required and neither is derivable from the other.
    """

    subject_id: str
    predicate: str
    object_json: dict[str, Any]
    valid_from: date
    source_id: str
    source_url: str
    extractor: str
    confidence: float
    evidence_span: str
    evidence_hash: str
    valid_to: date | None = None

    def __post_init__(self) -> None:
        if self.predicate not in PREDICATES:
            raise ValueError(
                f"unknown predicate {self.predicate!r}; add it to margin.facts "
                "and to survivorship_rule in a migration"
            )
        if not self.evidence_span.strip():
            raise ValueError(
                f"{self.predicate!r} has an empty evidence_span — §7.3: a fact "
                "without the exact text it came from cannot be bound to a sentence"
            )
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError(f"confidence out of range: {self.confidence}")
        if self.valid_to is not None and self.valid_to < self.valid_from:
            raise ValueError("valid_to precedes valid_from")

    @property
    def id(self) -> str:
        return fact_id(self.predicate, self.subject_id, self.object_json, self.source_url)

    def as_row(self) -> dict[str, Any]:
        return {
            "fact_id": self.id,
            "subject_id": self.subject_id,
            "predicate": self.predicate,
            "object_json": canonical_object(self.object_json),
            "valid_from": self.valid_from,
            "valid_to": self.valid_to,
            "source_id": self.source_id,
            "extractor": self.extractor,
            "confidence": self.confidence,
            # Bounded, because `evidence_span` is per fact and 600,000 facts
            # with a 4 kB span each is 2.4 GB in a 500 MB budget (§9.2). The
            # cap is generous enough for any sentence a letter could cite.
            "evidence_span": self.evidence_span.strip()[:600],
            "evidence_hash": self.evidence_hash,
        }


_INSERT = text(
    """
    INSERT INTO fact (fact_id, subject_id, predicate, object_json, valid_from,
                      valid_to, source_id, extractor, confidence,
                      evidence_span, evidence_hash)
    VALUES (:fact_id, CAST(:subject_id AS uuid), :predicate,
            CAST(:object_json AS jsonb), :valid_from, :valid_to,
            CAST(:source_id AS uuid), :extractor, :confidence,
            :evidence_span, :evidence_hash)
    ON CONFLICT (fact_id) DO NOTHING
    """
)


def assert_many(session: Session, claims: Sequence[Claim]) -> int:
    """Write claims. Returns how many were new.

    Re-asserting an existing claim is a success that inserts nothing, which is
    what makes a re-run of any extractor free (§7.3 consequence 1). The count
    returned is therefore "new facts", not "facts seen", and the gap between
    the two is the churn number worth watching: a weekly refresh whose churn
    jumps means the upstream format changed, not that the companies did.
    """
    if not claims:
        return 0
    rows = [c.as_row() for c in claims]
    result = session.execute(_INSERT, rows)
    # psycopg reports -1 for an executemany it could not count; fall back to a
    # second query rather than reporting a negative number as a count.
    n = db.affected(result)
    if n is not None and n >= 0:
        return n
    ids = [r["fact_id"] for r in rows]
    return int(
        session.execute(
            text("SELECT count(*) FROM fact WHERE fact_id = ANY(:ids)"), {"ids": ids}
        ).scalar()
        or 0
    )


def assert_one(session: Session, claim: Claim) -> bool:
    """`True` when the claim was new."""
    return assert_many(session, [claim]) == 1


def retract(session: Session, fact_ids: Iterable[str], *, reason: str = "") -> int:
    """Stop believing a fact. The only `UPDATE` this codebase runs on `fact`.

    Idempotent: a fact already retracted keeps its original `retracted_at`, so
    a replayed survivorship pass cannot rewrite history. `reason` is not stored
    on the row — `fact` has no column for it and adding one would make the
    ledger's shape depend on this function — it is returned to the caller to
    log, which is where §9.3's one-event-per-transition belongs.
    """
    ids = list(fact_ids)
    if not ids:
        return 0
    result = session.execute(
        text(
            "UPDATE fact SET retracted_at = now() "
            "WHERE fact_id = ANY(:ids) AND retracted_at IS NULL"
        ),
        {"ids": ids},
    )
    return db.affected(result) or 0


# ════════════════════════════════════════════════════════════════════════
# Sources
# ════════════════════════════════════════════════════════════════════════

_SOURCE = text(
    """
    INSERT INTO source (kind, url, robots_ok, evidence_hash)
    VALUES (:kind, :url, :robots_ok, :evidence_hash)
    RETURNING source_id
    """
)


def record_source(
    session: Session, *, kind: str, url: str, robots_ok: bool, body: bytes | str
) -> tuple[str, str]:
    """Record a fetch and return `(source_id, evidence_hash)`.

    One row per fetch, not per URL: `source.fetched_at` is what makes "the fact
    was true when we looked" answerable, and collapsing repeat fetches into one
    row would lose it. §9.7 keeps these rows permanently while
    `raw_document.body` is deleted after 30 days — the hash outlives the bytes,
    which is what lets a fact stay citable after its document is gone.
    """
    payload = body.encode("utf-8", "replace") if isinstance(body, str) else body
    digest = hashlib.sha256(payload).hexdigest()
    row = session.execute(
        _SOURCE, {"kind": kind, "url": url, "robots_ok": robots_ok, "evidence_hash": digest}
    ).one()
    return str(row.source_id), digest


def record_raw_document(session: Session, *, source_id: str, body: str) -> str:
    """Land the fetched bytes (doc 04: "store the raw bytes before parsing").

    **Not called for the bulk registry stream, and that is a decision.** §7.4's
    MCA design is explicit — "the ZIP is streamed, each row tested against the
    DPIIT CIN set, and only matches are inserted. Peak memory ~40 MB, peak disk
    0." Landing 2.3 million rows of source JSON to keep the 6 % that survive
    the filter would spend the entire 500 MB budget (§9.2) on bytes that exist
    to be thrown away. The provenance chain survives without them: `source`
    keeps the page's `evidence_hash` permanently and each fact keeps the exact
    `evidence_span` it was read from.
    """
    row = session.execute(
        text(
            "INSERT INTO raw_document (source_id, body) "
            "VALUES (CAST(:sid AS uuid), :body) RETURNING doc_id"
        ),
        {"sid": source_id, "body": body},
    ).one()
    return str(row.doc_id)


# ════════════════════════════════════════════════════════════════════════
# Survivorship — §7.3
# ════════════════════════════════════════════════════════════════════════
#
# One statement per strategy. Each finds the `(subject_id, predicate)` groups
# that have more than one live fact with more than one distinct value, ranks
# them by that strategy's ordering, and retracts everything below rank 1.
#
# `valid_to IS NULL AND retracted_at IS NULL` is "live", and it is the same
# predicate `ix_fact_live` indexes, so the scan is the index.

_TIER_VALUES = ", ".join(f"('{k}','{v}')" for k, v in sorted(SOURCE_TIER.items()))

#: `DEFAULT_TIER_ORDER` as a rank expression, lowest first. Appended to every
#: strategy's ORDER BY as the last tiebreak before `fact_id`, so that whatever
#: a strategy ranks on, two claims it cannot separate are separated by how well
#: sourced they are rather than by the hash of their own bytes. `fact_id` stays
#: on the end: when the tier is equal too, something has to be last, and it
#: should at least be stable for a fixed pair of claims.
_DEFAULT_TIER_RANK = (
    "coalesce(array_position(ARRAY["
    + ", ".join(f"'{t}'" for t in DEFAULT_TIER_ORDER)
    + "]::text[], l.tier), 2147483647)"
)

_LIVE_WITH_TIER = f"""
    live AS (
      SELECT f.fact_id, f.subject_id, f.predicate, f.object_json,
             f.valid_from, f.asserted_at,
             coalesce(t.tier, '{UNKNOWN_TIER}') AS tier
        FROM fact f
        JOIN source s ON s.source_id = f.source_id
        LEFT JOIN (VALUES {_TIER_VALUES}) AS t(kind, tier) ON t.kind = s.kind
       WHERE f.retracted_at IS NULL AND f.valid_to IS NULL
         AND f.predicate = ANY(:predicates)
         -- Cast on *both* branches. Postgres infers a parameter's type from
         -- its context, and a bare `:subjects IS NULL` gives it none, so the
         -- whole statement fails with "could not determine data type" whenever
         -- the filter is absent — which is the common case, since a tick-wide
         -- pass resolves every subject.
         AND (CAST(:subjects AS uuid[]) IS NULL
              OR f.subject_id = ANY(CAST(:subjects AS uuid[])))
    ),
    contested AS (
      SELECT subject_id, predicate
        FROM live
       GROUP BY subject_id, predicate
      HAVING count(DISTINCT object_json) > 1
    )
"""  # noqa: S608 - interpolates module constants only; values are bound

#: Newest first. `valid_from` is when the claim was true in the world and
#: `asserted_at` when we learned it, in that order: a source that publishes a
#: March status in May still describes March.
_MOST_RECENT = text(
    f"""
    WITH {_LIVE_WITH_TIER},
    ranked AS (
      SELECT l.fact_id,
             row_number() OVER (
               PARTITION BY l.subject_id, l.predicate
               ORDER BY l.valid_from DESC, l.asserted_at DESC,
                        {_DEFAULT_TIER_RANK}, l.fact_id
             ) AS rn
        FROM live l JOIN contested c USING (subject_id, predicate)
    )
    UPDATE fact SET retracted_at = now()
     WHERE fact_id IN (SELECT fact_id FROM ranked WHERE rn > 1)
       AND retracted_at IS NULL
    RETURNING fact_id
    """  # noqa: S608 - interpolates module constants only; values are bound
)

#: Tier order comes from the rule row. A tier absent from `tier_order` sorts
#: last, which is why `array_position` returning NULL is coalesced high rather
#: than treated as rank 0.
_HIGHEST_TIER = text(
    f"""
    WITH {_LIVE_WITH_TIER},
    ranked AS (
      SELECT l.fact_id,
             row_number() OVER (
               PARTITION BY l.subject_id, l.predicate
               ORDER BY coalesce(array_position(r.tier_order, l.tier), 2147483647),
                        l.valid_from DESC, l.asserted_at DESC,
                        {_DEFAULT_TIER_RANK}, l.fact_id
             ) AS rn
        FROM live l
        JOIN contested c USING (subject_id, predicate)
        JOIN survivorship_rule r ON r.predicate = l.predicate
    )
    UPDATE fact SET retracted_at = now()
     WHERE fact_id IN (SELECT fact_id FROM ranked WHERE rn > 1)
       AND retracted_at IS NULL
    RETURNING fact_id
    """  # noqa: S608 - interpolates module constants only; values are bound
)

#: "Most specific" is the value that says the most: the object with the most
#: keys, then the longest serialisation. `fintech.lending.bnpl` beats
#: `fintech`, and `{"city":"Pune","pin":"411001"}` beats `{"city":"Pune"}`.
_MOST_SPECIFIC = text(
    f"""
    WITH {_LIVE_WITH_TIER},
    ranked AS (
      SELECT l.fact_id,
             row_number() OVER (
               PARTITION BY l.subject_id, l.predicate
               ORDER BY (SELECT count(*) FROM jsonb_object_keys(l.object_json)) DESC,
                        length(l.object_json::text) DESC,
                        l.valid_from DESC, {_DEFAULT_TIER_RANK}, l.fact_id
             ) AS rn
        FROM live l JOIN contested c USING (subject_id, predicate)
    )
    UPDATE fact SET retracted_at = now()
     WHERE fact_id IN (SELECT fact_id FROM ranked WHERE rn > 1)
       AND retracted_at IS NULL
    RETURNING fact_id
    """  # noqa: S608 - interpolates module constants only; values are bound
)

#: `manual` retracts nothing. Both values stay live and the group is reported,
#: because for these predicates a conflict means our *resolution* is wrong — a
#: company cannot be in two YC batches, so two live batches is one entity that
#: should have been two, and retracting one would hide the ER defect.
_MANUAL_CONFLICTS = text(
    f"""
    WITH {_LIVE_WITH_TIER}
    SELECT c.subject_id, c.predicate, count(*) AS live_values
      FROM contested c
      JOIN live l USING (subject_id, predicate)
     GROUP BY c.subject_id, c.predicate
    """  # noqa: S608 - interpolates module constants only; values are bound
)

_STRATEGY_SQL: Final[dict[str, Any]] = {
    "most_recent": _MOST_RECENT,
    "highest_tier": _HIGHEST_TIER,
    "most_specific": _MOST_SPECIFIC,
}


def rules(session: Session) -> dict[str, tuple[str, list[str] | None]]:
    """`survivorship_rule`, as a dict. Seeded by migration 0002."""
    return {
        r.predicate: (r.strategy, list(r.tier_order) if r.tier_order else None)
        for r in session.execute(
            text("SELECT predicate, strategy, tier_order FROM survivorship_rule")
        )
    }


def missing_rules(session: Session) -> list[str]:
    """Predicates this module can emit that no rule covers.

    §7.3 says disagreement is "resolved per field and recorded, never a silent
    overwrite". A predicate with no rule has no resolution, so this is checked
    in CI rather than discovered by a conflict in production.
    """
    return sorted(PREDICATES - set(rules(session)))


def resolve_conflicts(
    session: Session, *, subject_ids: Sequence[str] | None = None
) -> dict[str, Any]:
    """Apply §7.3's survivorship rules. Returns what was retracted and why.

    Scoped to `subject_ids` when given — the `extract` handler passes the
    companies it just touched, so a weekly refresh does not re-rank the whole
    ledger. With no scope it runs over everything, which is what the nightly
    sweep wants.
    """
    by_strategy: dict[str, list[str]] = {}
    for predicate, (strategy, _tiers) in rules(session).items():
        if predicate not in SINGLE_VALUED:
            # Survivorship answers "which of two contradictory values is true".
            # Two press mentions are not contradictory, so a multi-valued
            # predicate is never contested and its rule row is inert.
            continue
        by_strategy.setdefault(strategy, []).append(predicate)

    params: dict[str, Any] = {
        "subjects": list(subject_ids) if subject_ids else None,
    }
    retracted: dict[str, int] = {}
    for strategy, predicates in sorted(by_strategy.items()):
        if strategy == "manual":
            continue
        stmt = _STRATEGY_SQL.get(strategy)
        if stmt is None:  # pragma: no cover - the CHECK constraint forbids it
            raise RuntimeError(f"survivorship strategy {strategy!r} has no statement")
        rows = session.execute(stmt, {**params, "predicates": predicates}).all()
        if rows:
            retracted[strategy] = len(rows)

    manual_predicates = by_strategy.get("manual", [])
    manual: list[dict[str, Any]] = []
    if manual_predicates:
        manual = [
            {
                "subject_id": str(r.subject_id),
                "predicate": r.predicate,
                "live_values": int(r.live_values),
            }
            for r in session.execute(
                _MANUAL_CONFLICTS, {**params, "predicates": manual_predicates}
            )
        ]

    return {
        "retracted": retracted,
        "retracted_total": sum(retracted.values()),
        # Not an error and not hidden: a non-empty list is a queue of entities
        # whose resolution needs a human, and /ingest/status reports it.
        "manual_conflicts": manual,
    }


def live_fact_counts(session: Session, *, minimum: int = 3) -> dict[str, float]:
    """M1's exit test, as a query.

    > 150k companies with >= 3 facts each

    Counts *distinct live predicates* per company, not fact rows. Three rows of
    `in_the_news` from three outlets covering one funding round is one thing we
    know about a company, and a milestone that counts it as three is measuring
    its own duplication.
    """
    row = session.execute(
        text(
            """
            WITH per_company AS (
              SELECT c.company_id,
                     count(DISTINCT f.predicate) AS predicates
                FROM company c
                LEFT JOIN fact f
                  ON f.subject_id = c.entity_id
                 AND f.retracted_at IS NULL
               GROUP BY c.company_id
            )
            SELECT count(*)                                        AS companies,
                   count(*) FILTER (WHERE predicates >= :minimum)  AS at_or_above,
                   coalesce(min(predicates), 0)                    AS min_predicates,
                   coalesce(round(avg(predicates), 2), 0)          AS mean_predicates,
                   coalesce(max(predicates), 0)                    AS max_predicates
              FROM per_company
            """
        ),
        {"minimum": minimum},
    ).one()
    return {
        "companies": int(row.companies),
        "at_or_above_minimum": int(row.at_or_above),
        "minimum": minimum,
        "min_predicates": int(row.min_predicates),
        "mean_predicates": float(row.mean_predicates),
        "max_predicates": int(row.max_predicates),
    }
