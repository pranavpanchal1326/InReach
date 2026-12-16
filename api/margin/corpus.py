"""Landing — how a parsed row becomes rows in the shared corpus.

Every source adapter produces `CompanyRecord`s and `PersonRecord`s; this module
is the only thing that writes `entity`, `company`, `person`, `affiliation` and
`entity_block`. One writer, because the blocking keys and the rows they point
at have to be written in the same transaction: an entity with no blocking keys
is an entity entity resolution can never see, and it fails silently.

**Ingestion creates; resolution merges.** A record with no CIN and no known
domain gets a *new* entity, even when a company with a similar name already
exists. That is §7.5's architecture rather than a shortcut: a fuzzy match made
at write time is a merge decision with no row in `er_decision`, no score, no
signals and no way to undo it, and §7.5's "Why 10x" is precisely that every
near-miss should be a row. So the only matches made here are the exact ones —
CIN, and a registered domain already in a blocking key — and everything else is
left for the resolver to judge and record.

**Why batched SQL and not the ORM.** M1 lands 150,000 companies. The ORM's unit
of work would issue one `INSERT` per row plus one `SELECT` per relationship
load; at 150,000 rows that is the difference between minutes and hours, and the
tick has a `budget_ms`. Every statement here is written out, takes a list of
dicts, and runs once per batch.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable, Sequence
from datetime import date
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import db, normalize
from margin.facts import Claim, assert_many
from margin.ops import erase

#: Rows per statement. Large enough that the per-statement overhead disappears,
#: small enough that one failure rolls back a batch rather than an import, and
#: small enough that the parameter list stays well inside Postgres' 65,535
#: bound parameters at eleven columns a row.
BATCH = 1_000


@dataclasses.dataclass(slots=True)
class CompanyRecord:
    """A company as one source saw it, before it is a row.

    `claims` are built by the source's extractor and carry their own evidence;
    this module fills in `subject_id` once the entity exists, which is the one
    field an extractor cannot know.
    """

    name: str
    cin: str | None = None
    domain: str | None = None
    sector: str | None = None
    hq_city: str | None = None
    description: str | None = None
    tech_csv: str | None = None
    recent_text: str | None = None
    #: Extra blocking keys the source can offer that are not derivable from the
    #: fields above — a source-native slug, for instance.
    extra_block_keys: tuple[str, ...] = ()
    #: `(company_id, entity_id)` when the caller has *already* resolved the
    #: subject exactly and wants no resolution attempted — a press headline
    #: whose name matched a known company by `find_by_name`, for instance.
    #: Honoured ahead of CIN and domain, because a caller that pins has more
    #: than this record's fields to go on.
    pinned: tuple[str, str] | None = None
    claims: list[ClaimDraft] = dataclasses.field(default_factory=list)
    people: list[PersonRecord] = dataclasses.field(default_factory=list)

    @property
    def norm_name(self) -> str:
        return normalize.norm_name(self.name)

    def block_keys(self) -> list[str]:
        """§7.5's keys, in its order of strength, plus the containment key.

        A key is emitted only when its input exists. An empty or free-mail
        domain produces nothing rather than a `dom:` key with an empty value —
        which would put every domainless company in one block and fuse the
        register.
        """
        keys: list[str] = []
        parsed = normalize.parse_cin(self.cin)
        if parsed is not None:
            keys.append(f"cin:{parsed.cin}")
        domain = normalize.registered_domain(self.domain)
        if domain:
            keys.append(f"dom:{domain}")
        phonetic = normalize.phonetic_key(self.name)
        if phonetic:
            keys.append(f"ph:{phonetic}")
        token = normalize.first_token(self.name)
        if token and len(token) >= 3:
            keys.append(f"tok:{token}")
        for band in normalize.trigram_bands(self.name):
            keys.append(f"tg:{band}")
        keys.extend(self.extra_block_keys)
        # Deduplicated and ordered, so the same record always writes the same
        # key set and `ON CONFLICT DO NOTHING` is a true no-op on a re-run.
        return sorted({k for k in keys if k and len(k) <= 200})


@dataclasses.dataclass(slots=True)
class PersonRecord:
    """A person a source named, with the role it named them in.

    `public_role` only — §Appendix B's column comment is "nothing inferred".
    A founder named on a company's own YC page is a public role; a title
    guessed from a commit e-mail is not.
    """

    name: str
    public_role: str | None = None
    valid_from: date | None = None
    claims: list[ClaimDraft] = dataclasses.field(default_factory=list)


@dataclasses.dataclass(frozen=True, slots=True)
class ClaimDraft:
    """A claim whose subject is not known yet.

    The source knows the predicate, the value and the exact text it read them
    from; it does not know the entity id, because the entity may not exist. The
    split exists so that an extractor is a pure function of a parsed row, which
    is what makes it testable without a database.
    """

    predicate: str
    object_json: dict[str, Any]
    valid_from: date
    evidence_span: str
    confidence: float = 0.9
    valid_to: date | None = None

    def bind(
        self, subject_id: str, *, source_id: str, source_url: str, extractor: str, evidence_hash: str
    ) -> Claim:
        return Claim(
            subject_id=subject_id,
            predicate=self.predicate,
            object_json=self.object_json,
            valid_from=self.valid_from,
            valid_to=self.valid_to,
            source_id=source_id,
            source_url=source_url,
            extractor=extractor,
            confidence=self.confidence,
            evidence_span=self.evidence_span,
            evidence_hash=evidence_hash,
        )


@dataclasses.dataclass(frozen=True, slots=True)
class Provenance:
    """The fetch a batch of records came from."""

    source_id: str
    source_url: str
    extractor: str
    evidence_hash: str


# ════════════════════════════════════════════════════════════════════════
# Statements
# ════════════════════════════════════════════════════════════════════════

_FIND_BY_CIN = text(
    """
    SELECT c.cin, c.company_id, c.entity_id
      FROM company c WHERE c.cin = ANY(:cins)
    """
)

_FIND_BY_BLOCK = text(
    """
    SELECT b.block_key, c.company_id, c.entity_id
      FROM entity_block b
      JOIN company c ON c.entity_id = b.entity_id
     WHERE b.block_key = ANY(:keys)
    """
)

_INSERT_ENTITY = text(
    """
    INSERT INTO entity (kind, canonical_name) VALUES (:kind, :name)
    RETURNING entity_id
    """
)

_INSERT_COMPANY = text(
    """
    INSERT INTO company (entity_id, name, domain, cin, sector, hq_city,
                         description, tech_csv, recent_text)
    VALUES (CAST(:entity_id AS uuid), :name, :domain, :cin, CAST(:sector AS ltree),
            :hq_city, :description, :tech_csv, :recent_text)
    RETURNING company_id
    """
)

#: Only ever fills a gap, never overwrites. A later source that knows the
#: domain should be able to supply it; a later source that does *not* know it
#: must not erase what an earlier one did. Contradictions between two known
#: values are not resolved here at all — they are `fact` rows and §7.3's
#: survivorship decides, because this table is a projection and the ledger is
#: the record.
_ENRICH_COMPANY = text(
    """
    UPDATE company
       SET domain      = coalesce(domain, :domain),
           cin         = coalesce(cin, :cin),
           sector      = coalesce(sector, CAST(:sector AS ltree)),
           hq_city     = coalesce(hq_city, :hq_city),
           description = coalesce(description, :description),
           tech_csv    = coalesce(tech_csv, :tech_csv),
           recent_text = coalesce(recent_text, :recent_text)
     WHERE company_id = CAST(:company_id AS uuid)
    """
)

_INSERT_BLOCKS = text(
    """
    INSERT INTO entity_block (block_key, entity_id)
    VALUES (:block_key, CAST(:entity_id AS uuid))
    ON CONFLICT (block_key, entity_id) DO NOTHING
    """
)

_INSERT_PERSON = text(
    """
    INSERT INTO person (entity_id, name, public_role)
    VALUES (CAST(:entity_id AS uuid), :name, :public_role)
    RETURNING person_id
    """
)

_INSERT_AFFILIATION = text(
    """
    INSERT INTO affiliation (person_id, company_id, role, valid_from)
    VALUES (CAST(:person_id AS uuid), CAST(:company_id AS uuid), :role, :valid_from)
    ON CONFLICT (person_id, company_id, role) DO NOTHING
    """
)


_FIND_BY_NAME_BLOCK = text(
    """
    SELECT c.company_id, c.entity_id, c.name
      FROM entity_block b
      JOIN company c ON c.entity_id = b.entity_id
     WHERE b.block_key = ANY(:keys)
    """
)


def find_by_name(session: Session, name: str) -> tuple[str, str] | None:
    """An existing company whose *normalised* name is exactly this one.

    For a source that knows a name and nothing else — a press headline — and
    wants to attach a fact to a company the corpus already holds rather than
    invent a new entity from a noun phrase.

    Deliberately exact after normalisation, and deliberately not fuzzy. The
    blocking keys narrow the candidates; `norm_name` equality decides. Anything
    looser is entity resolution's job (§7.5), which keeps a row to show for
    every decision — and a regex that guesses here would be making merge
    decisions with nothing to show for them.

    Returns `None` when two or more entities share the normalised name. That is
    an unresolved duplicate, and attaching a fact to an arbitrary one of them is
    worse than attaching it to neither; the caller counts the miss and the
    review queue is where it gets settled.
    """
    target = normalize.norm_name(name)
    if len(target) < 3:
        return None
    keys = CompanyRecord(name=name).block_keys()
    if not keys:
        return None
    hits = {
        (str(r.company_id), str(r.entity_id))
        for r in session.execute(_FIND_BY_NAME_BLOCK, {"keys": keys})
        if normalize.norm_name(str(r.name)) == target
    }
    if len(hits) != 1:
        return None
    return next(iter(hits))


def _chunks(items: Sequence[Any], size: int = BATCH) -> Iterable[Sequence[Any]]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


def land_many(
    session: Session, records: Sequence[CompanyRecord], prov: Provenance
) -> dict[str, Any]:
    """Write a batch of company records and their facts.

    Returns counts, not ids: at 1,000 records a batch the caller wants the
    totals, and a caller that needs an id asked for one record.

    The order inside one batch matters and is this: resolve what exists, insert
    what does not, write blocking keys, then write facts. Facts last because a
    fact's subject must exist, and blocking keys before facts because a crash
    between the two leaves an entity that is resolvable but under-described,
    while the other order leaves one that is described but invisible.
    """
    if not records:
        return {"records": 0, "companies_created": 0, "companies_matched": 0, "facts_new": 0}

    # ── 1. resolve by exact CIN ──────────────────────────────────────────
    cins: dict[str, str] = {}
    for record in records:
        parsed = normalize.parse_cin(record.cin)
        if parsed is not None:
            cins[parsed.cin] = record.name
    by_cin: dict[str, tuple[str, str]] = {}
    if cins:
        for chunk in _chunks(list(cins), BATCH):
            for row in session.execute(_FIND_BY_CIN, {"cins": list(chunk)}):
                by_cin[row.cin] = (str(row.company_id), str(row.entity_id))

    # ── 2. resolve by a registered domain already in a blocking key ──────
    want_domains: set[str] = set()
    for record in records:
        domain = normalize.registered_domain(record.domain)
        if domain:
            want_domains.add(f"dom:{domain}")
    by_domain: dict[str, tuple[str, str]] = {}
    if want_domains:
        for chunk in _chunks(sorted(want_domains), BATCH):
            for row in session.execute(_FIND_BY_BLOCK, {"keys": list(chunk)}):
                # First match wins and the rest are left to the resolver. Two
                # companies on one registered domain is a real thing (a holding
                # company and its brand), and picking one here is a projection
                # choice, not a merge: nothing is destroyed and `er_decision`
                # still gets the pair.
                by_domain.setdefault(row.block_key, (str(row.company_id), str(row.entity_id)))

    created = matched = 0
    claims: list[Claim] = []
    block_rows: list[dict[str, str]] = []
    enrich_rows: list[dict[str, Any]] = []
    person_work: list[tuple[str, PersonRecord]] = []

    for record in records:
        parsed = normalize.parse_cin(record.cin)
        domain = normalize.registered_domain(record.domain)
        hit = record.pinned
        if hit is None and parsed is not None:
            hit = by_cin.get(parsed.cin)
        if hit is None and domain:
            hit = by_domain.get(f"dom:{domain}")

        if hit is None:
            entity_id = str(
                session.execute(
                    _INSERT_ENTITY, {"kind": "company", "name": record.name[:300]}
                ).scalar_one()
            )
            company_id = str(
                session.execute(
                    _INSERT_COMPANY,
                    {
                        "entity_id": entity_id,
                        "name": record.name[:300],
                        "domain": domain,
                        "cin": parsed.cin if parsed else None,
                        "sector": record.sector,
                        "hq_city": record.hq_city,
                        "description": record.description,
                        "tech_csv": record.tech_csv,
                        "recent_text": record.recent_text,
                    },
                ).scalar_one()
            )
            created += 1
            # Cache within the batch, so two rows for one CIN in the same file
            # do not become two entities. The register does contain duplicates.
            if parsed is not None:
                by_cin[parsed.cin] = (company_id, entity_id)
            if domain:
                by_domain.setdefault(f"dom:{domain}", (company_id, entity_id))
        else:
            company_id, entity_id = hit
            matched += 1
            enrich_rows.append(
                {
                    "company_id": company_id,
                    "domain": domain,
                    "cin": parsed.cin if parsed else None,
                    "sector": record.sector,
                    "hq_city": record.hq_city,
                    "description": record.description,
                    "tech_csv": record.tech_csv,
                    "recent_text": record.recent_text,
                }
            )

        for key in record.block_keys():
            block_rows.append({"block_key": key, "entity_id": entity_id})
        for draft in record.claims:
            claims.append(
                draft.bind(
                    entity_id,
                    source_id=prov.source_id,
                    source_url=prov.source_url,
                    extractor=prov.extractor,
                    evidence_hash=prov.evidence_hash,
                )
            )
        for person in record.people:
            person_work.append((company_id, person))

    for chunk in _chunks(enrich_rows, BATCH):
        session.execute(_ENRICH_COMPANY, list(chunk))
    for chunk in _chunks(block_rows, BATCH):
        session.execute(_INSERT_BLOCKS, list(chunk))

    # M10 — §9.6's tombstone, checked here rather than inside `_land_person`.
    #
    # > Without it, erasure is undone by the next ingestion run, which would be
    # > a compliance failure that looks like a bug.
    #
    # This is that run. DPIIT and YC re-land the same founders on every
    # cadence, so an erasure with nothing standing in front of this loop
    # survives until the next fetch — one hour, for `rss_funding`.
    #
    # **The refusal is counted and returned, not swallowed.** A silent skip
    # would make `people_created` drop with no explanation, which is
    # indistinguishable from an extractor that stopped finding people; and
    # §9.11's argument about a job that silently stops applies just as well to
    # a guard that silently fires. The guard is in the caller rather than in
    # `_land_person` because this is the one place that holds the pair the
    # tombstone is keyed on — a company and a name — before anything is
    # inserted or matched.
    people_created = 0
    people_refused = 0
    for company_id, person in person_work:
        if erase.is_tombstoned(session, company_id, (person.name or "").strip()):
            people_refused += 1
            continue
        people_created += _land_person(session, company_id, person, prov, claims)

    facts_new = 0
    for chunk in _chunks(claims, BATCH):
        facts_new += assert_many(session, list(chunk))

    return {
        "records": len(records),
        "companies_created": created,
        "companies_matched": matched,
        "people_created": people_created,
        # M10. Zero on every normal run, which is why it is reported rather
        # than logged: the number that matters is that it is *not* zero after
        # an erasure, and `tools/m10.py drill` asserts exactly that by
        # re-running an ingest over an erased founder.
        "people_refused_by_tombstone": people_refused,
        "block_keys": len(block_rows),
        "facts_seen": len(claims),
        "facts_new": facts_new,
    }


@dataclasses.dataclass(frozen=True, slots=True)
class FoundPerson:
    person_id: str
    entity_id: str


_PEOPLE_AT_COMPANY = text(
    """
    SELECT p.person_id, p.entity_id, p.name
      FROM person p
      JOIN affiliation a ON a.person_id = p.person_id
     WHERE a.company_id = CAST(:cid AS uuid)
     ORDER BY (lower(p.name) = lower(:name)) DESC, p.person_id
    """
)


def find_person_at_company(session: Session, company_id: str, name: str) -> FoundPerson | None:
    """The person at this company whose name has `normalize.person_key(name)`.

    The one matcher for both writers of `person` — this module's landing path
    and `replies.referral.chain` — and the identity `ops.erase.identity_hash`
    keys its tombstone on. Three places that must agree, so one function.

    Scoped to one company, as before: P3.5 widens *what counts as the same
    spelling*, not *where a person is looked for*. Two "Vivek Kumar"s at two
    companies stay two people. The key is compared in Python because a company
    has a handful of people and `person_key`'s accent fold has no exact SQL
    twin; an exact `lower(name)` match is still preferred when there is one, so
    a company that already holds two rows with one key resolves the way it did.
    """
    key = normalize.person_key(name)
    if not key:
        return None
    for row in session.execute(_PEOPLE_AT_COMPANY, {"cid": company_id, "name": name}).all():
        if normalize.person_key(row.name) == key:
            return FoundPerson(person_id=str(row.person_id), entity_id=str(row.entity_id))
    return None


def _land_person(
    session: Session,
    company_id: str,
    person: PersonRecord,
    prov: Provenance,
    claims: list[Claim],
) -> int:
    """One person, their entity, and their affiliation to a company.

    Within a company a person is matched on `normalize.person_key`, so a
    respelling ("Dr. Rahul Sharma.") is the same person (P3.5). Across
    companies resolution is **not** attempted: a name-only match there would
    merge every Rahul Sharma in the register into one person. So duplicates
    across companies are left as duplicates — visible, countable, and not
    silently fused — and §11.7's cap also counts per inbox, which is what
    bounds a human reachable through two rows at one address.
    """
    name = (person.name or "").strip()
    if not name:
        return 0
    role = (person.public_role or "founder").strip()[:120]
    existing = find_person_at_company(session, company_id, name[:300])
    if existing is None:
        entity_id = str(
            session.execute(_INSERT_ENTITY, {"kind": "person", "name": name[:300]}).scalar_one()
        )
        person_id = str(
            session.execute(
                _INSERT_PERSON,
                {"entity_id": entity_id, "name": name[:300], "public_role": role},
            ).scalar_one()
        )
        created = 1
    else:
        person_id, entity_id = str(existing.person_id), str(existing.entity_id)
        created = 0
    session.execute(
        _INSERT_AFFILIATION,
        {
            "person_id": person_id,
            "company_id": company_id,
            "role": role,
            "valid_from": person.valid_from or date.today(),
        },
    )
    for key in (f"ph:{normalize.phonetic_key(name)}", f"tok:{normalize.first_token(name)}"):
        if len(key) > 4:
            session.execute(_INSERT_BLOCKS, {"block_key": key, "entity_id": entity_id})
    for draft in person.claims:
        claims.append(
            draft.bind(
                entity_id,
                source_id=prov.source_id,
                source_url=prov.source_url,
                extractor=prov.extractor,
                evidence_hash=prov.evidence_hash,
            )
        )
    return created


#: Key prefixes `reblock` owns, because it can recompute all of them from the
#: `company` row alone. `yc:` and anything else a source contributed through
#: `CompanyRecord.extra_block_keys` is deliberately absent: those are not
#: derivable from stored columns, so deleting them would destroy a key that
#: only a re-ingest could put back.
DERIVED_PREFIXES: Final[tuple[str, ...]] = ("cin:", "dom:", "ph:", "tok:", "tg:")

_REBLOCK_PAGE = text(
    """
    SELECT c.entity_id, c.name, c.domain, c.cin
      FROM company c
     WHERE c.entity_id > CAST(:after AS uuid) OR CAST(:after AS uuid) IS NULL
     ORDER BY c.entity_id
     LIMIT :limit
    """
)

_DELETE_STALE_BLOCKS = text(
    """
    DELETE FROM entity_block
     WHERE entity_id = CAST(:entity_id AS uuid)
       AND block_key <> ALL(CAST(:keep AS text[]))
       AND split_part(block_key, ':', 1) || ':' = ANY(CAST(:prefixes AS text[]))
    """
)


def reblock(
    session: Session, *, after: str | None = None, limit: int = 5000
) -> dict[str, Any]:
    """Recompute every derived blocking key, dropping the ones that no longer
    apply. Returns what moved and where to resume.

    `land_many` writes blocks with `ON CONFLICT DO NOTHING`, which makes
    `entity_block` append-only: correct for re-ingesting the same company
    twice, and wrong the moment `normalize` changes. A stale key is not a
    harmless extra — it widens the block it is in, and a block over
    `er.BLOCK_CAP` is skipped whole, so dead keys cost recall on the live ones
    beside them. Fixing a normalisation defect without this is fixing it only
    for companies landed afterwards.

    Scoped to `DERIVED_PREFIXES` and resumable by `entity_id`, so a corpus too
    large for one transaction is reblocked a page at a time.
    """
    rows = session.execute(_REBLOCK_PAGE, {"after": after, "limit": limit}).all()
    added = removed = 0
    last: str | None = None
    for row in rows:
        last = str(row.entity_id)
        record = CompanyRecord(name=row.name, domain=row.domain, cin=row.cin)
        keep = [k for k in record.block_keys() if k.startswith(DERIVED_PREFIXES)]
        stale = session.execute(
            _DELETE_STALE_BLOCKS,
            {
                "entity_id": last,
                # An empty array is a legitimate answer — a company whose
                # name normalises to nothing keeps no derived key — and
                # `<> ALL('{}')` is true for every row, which is what we
                # want: delete them all.
                "keep": keep,
                "prefixes": list(DERIVED_PREFIXES),
            },
        )
        removed += int(db.affected(stale) or 0)
        for key in keep:
            inserted = session.execute(
                _INSERT_BLOCKS, {"block_key": key, "entity_id": last}
            )
            added += int(db.affected(inserted) or 0)
    return {
        "companies": len(rows),
        "keys_added": added,
        "keys_removed": removed,
        "resume_after": last,
        "done": len(rows) < limit,
    }


def counts(session: Session) -> dict[str, int]:
    """Corpus size, for the exit test and §9.3's dashboard."""
    row = session.execute(
        text(
            """
            SELECT (SELECT count(*) FROM entity)          AS entities,
                   (SELECT count(*) FROM company)         AS companies,
                   (SELECT count(*) FROM person)          AS people,
                   (SELECT count(*) FROM affiliation)     AS affiliations,
                   (SELECT count(*) FROM entity_block)    AS block_keys,
                   (SELECT count(*) FROM fact)            AS facts,
                   (SELECT count(*) FROM fact WHERE retracted_at IS NOT NULL) AS retracted,
                   (SELECT count(*) FROM source)          AS sources,
                   (SELECT count(*) FROM raw_document)    AS raw_documents,
                   (SELECT count(*) FROM er_decision)     AS er_decisions
            """
        )
    ).one()
    return {k: int(v) for k, v in row._mapping.items()}
