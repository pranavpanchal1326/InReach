"""The schema of record — Appendix B.

Appendix B in BLUEPRINT.md is **generated from this file's migrations**, never
hand-maintained (§11.13). `docs/22` F0 happened because two schemas existed in
one repository; a document that restates a schema by hand is the second one.
`margin.schema_summary` regenerates the appendix from `alembic upgrade head`
against an empty database, and CI fails on any difference.

Grouped exactly as Appendix B groups them:

1. shared corpus — one copy, read by every user (§11.1)
2. per user — row-level security on `user_id`, asserted in CI (M4)
3. control plane and audit — platform-owned

Conventions, stated once:

- Surrogate keys are `uuid` with a database-side default, except `fact_id`
  (a content hash, §7.3), `work_id`/`audit_id` (`bigserial`, so the queue and
  the log order by insertion) and natural keys where the natural key is the
  identity.
- Enumerations are `text` + `CHECK`, not Postgres `enum`. Forward-only
  migrations (§11.13) make `ALTER TYPE ... ADD VALUE` a trap: it cannot be
  reverted, and until PG12 could not run inside a transaction.
- `timestamptz` everywhere. §11.6 schedules in UTC; a naive timestamp in a
  product that sends mail in a recipient's local morning is a bug waiting.
- Per-user tables carry `user_id` from this first migration (§10.1 principle 5).
"""

from __future__ import annotations

from pgvector.sqlalchemy import HALFVEC
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, REAL, TSVECTOR, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from margin.types import LTree

# Deterministic constraint and index names. The schema diff job compares names,
# so letting SQLAlchemy invent them per run would make the diff unstable.
NAMING = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s",
    "pk": "pk_%(table_name)s",
}

PLATFORM_SCOPE = "00000000-0000-0000-0000-000000000000"


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


def _uuid_pk(name: str) -> Mapped[str]:
    return mapped_column(
        name, UUID(as_uuid=False), primary_key=True, server_default=func.gen_random_uuid()
    )


def _now() -> Mapped[str]:
    return mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


# ════════════════════════════════════════════════════════════════════════
# 1 — Shared corpus (§11.1: one copy, read by every user)
# ════════════════════════════════════════════════════════════════════════


class Entity(Base):
    """The resolution target — a company or a person, before it is either."""

    __tablename__ = "entity"

    entity_id: Mapped[str] = _uuid_pk("entity_id")
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    canonical_name: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = _now()

    __table_args__ = (
        CheckConstraint("kind IN ('company','person')", name="kind"),
        Index("ix_entity_canonical_name", "canonical_name"),
    )


class EntityBlock(Base):
    """Blocking keys for entity resolution (§7.5). Many keys per entity."""

    __tablename__ = "entity_block"

    block_key: Mapped[str] = mapped_column(Text, primary_key=True)
    entity_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("entity.entity_id", ondelete="CASCADE"),
        primary_key=True,
    )

    __table_args__ = (
        # The primary key serves "who else is in this block?". Blocking also
        # needs "what blocks is this entity in?" — on every merge, to move the
        # absorbed entity's keys — and that read scans the table without this.
        Index("ix_entity_block_entity_id", "entity_id"),
    )


class EntityMerge(Base):
    """A merge that happened, and whether it can be undone.

    `reversible` is not decoration: an irreversible merge of two real companies
    is unrecoverable, so the ER review queue has to know which decisions it can
    still take back.
    """

    __tablename__ = "entity_merge"

    surviving_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("entity.entity_id"), primary_key=True
    )
    absorbed_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("entity.entity_id"), primary_key=True
    )
    decided_at: Mapped[str] = _now()
    reversible: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    #: Set when the merge was undone. The row is never deleted: §7.5 keeps human
    #: decisions as labelled training data, and a merge that was made and then
    #: reversed is the most informative label of all — a scored pair the scorer
    #: got wrong. `DELETE` would throw away exactly the examples worth learning
    #: from. See migration 0003.
    reversed_at: Mapped[str | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    reversed_by: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint("surviving_id <> absorbed_id", name="not_self"),
        CheckConstraint(
            "(reversed_at IS NULL) = (reversed_by IS NULL)",
            name="reversal_is_attributed",
        ),
        # An entity absorbed by two live survivors at once is not a merge, it is
        # a contradiction, and `entity_canonical` would return two canonical ids
        # for it and double every count taken through the view. Partial, so an
        # entity split off and later merged elsewhere is still allowed — the
        # sequence a reviewer correcting a mistake actually produces.
        Index(
            "one_live_absorber",
            "absorbed_id",
            unique=True,
            postgresql_where=text("reversed_at IS NULL"),
        ),
        Index(
            "ix_entity_merge_surviving",
            "surviving_id",
            postgresql_where=text("reversed_at IS NULL"),
        ),
    )


class ErDecision(Base):
    """Every pair the resolver judged, with the signals it judged on.

    `left`/`right` in Appendix B are spelled `left_id`/`right_id` here. `LEFT`
    and `RIGHT` are function keywords in Postgres, so unquoted hand-written SQL
    against those names fails — and §7.12's forensics are hand-written SQL.
    """

    __tablename__ = "er_decision"

    pair_id: Mapped[str] = mapped_column(Text, primary_key=True)
    left_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("entity.entity_id"), nullable=False
    )
    right_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("entity.entity_id"), nullable=False
    )
    score: Mapped[float] = mapped_column(REAL, nullable=False)
    signals: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    decision: Mapped[str] = mapped_column(Text, nullable=False)
    # §7.5's DDL carries this and Appendix B had lost it. Without it the review
    # queue cannot say who decided, and §7.5's whole claim — "human decisions
    # become labelled training data" — needs the label's author.
    decided_by: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[str] = _now()

    __table_args__ = (
        # §7.5's five values, not three. 'auto_merge' and 'human_merge' are the
        # same edge in the graph and different rows in a training set, so
        # collapsing them to 'merge' destroys the only labels this table exists
        # to collect.
        CheckConstraint(
            "decision IN ('auto_merge','pending','rejected','human_merge','human_split')",
            name="decision",
        ),
        CheckConstraint("score >= 0 AND score <= 1", name="score_range"),
        # `pair_id` is the hash of the *sorted* id pair (§7.5), so the stored
        # order has to be sorted too — otherwise one pair gets two rows and the
        # content address stops being an address.
        CheckConstraint("left_id < right_id", name="pair_sorted"),
        # A human decision is attributable; an automatic one is not pretended to be.
        CheckConstraint(
            "(decision IN ('human_merge','human_split')) = (decided_by IS NOT NULL)",
            name="human_decisions_are_attributed",
        ),
        Index(
            "ix_er_decision_decision",
            "decision",
            "score",
            postgresql_where=text("decision = 'pending'"),
        ),
        # The resolver asks "have I judged this entity against anything?" far
        # more often than it asks about a pair, and it asks from either side.
        Index("ix_er_decision_left_id", "left_id"),
        Index("ix_er_decision_right_id", "right_id"),
    )


class Company(Base):
    """A company. `sector` is one `ltree` path — ADR-0001."""

    __tablename__ = "company"

    company_id: Mapped[str] = _uuid_pk("company_id")
    entity_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("entity.entity_id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    domain: Mapped[str | None] = mapped_column(Text)
    cin: Mapped[str | None] = mapped_column(String(21))
    sector: Mapped[str | None] = mapped_column(LTree)
    hq_city: Mapped[str | None] = mapped_column(Text)
    hq_timezone: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'Asia/Kolkata'")
    )
    description: Mapped[str | None] = mapped_column(Text)
    tech_csv: Mapped[str | None] = mapped_column(Text)
    recent_text: Mapped[str | None] = mapped_column(Text)
    #: Generated, never written (migration 0006). `corpus._ENRICH_COMPANY`
    #: fills `description` and `tech_csv` gaps long after the row is inserted,
    #: and a derived column that application code maintains is one that
    #: eventually disagrees with the row it is derived from. The expression is
    #: §7.6's, including `simple` for `name` and `tech_csv` so an exact
    #: technology token survives stemming.
    search: Mapped[str | None] = mapped_column(
        TSVECTOR,
        Computed(
            "setweight(to_tsvector('simple', coalesce(name, '')), 'A') || "
            "setweight(to_tsvector('english', coalesce(description, '')), 'B') || "
            "setweight(to_tsvector('simple', coalesce(tech_csv, '')), 'A') || "
            "setweight(to_tsvector('english', coalesce(recent_text, '')), 'C')",
            persisted=True,
        ),
    )
    embedding: Mapped[list[float] | None] = mapped_column(HALFVEC(384))
    #: md5 of the document text **as it is now** — see `company_doc_text()`.
    embed_digest: Mapped[bytes | None] = mapped_column(
        LargeBinary,
        Computed(
            "decode(md5(company_doc_text(name, sector::text, tech_csv, "
            "description, recent_text)), 'hex')",
            persisted=True,
        ),
    )
    #: md5 of the document text the stored `embedding` was built from. The pair
    #: is the staleness test, and `ix_company_embed_stale` is its index.
    embedded_digest: Mapped[bytes | None] = mapped_column(LargeBinary)
    #: Which model produced `embedding`. Two models' vectors are not comparable
    #: (§7.6 measured the swap), and nothing in a vector says which one made it.
    embed_model: Mapped[str | None] = mapped_column(Text)
    embedded_at: Mapped[str | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        # One company row per entity: `entity` is the resolution target, so a
        # second company row for the same entity is a resolution bug, not data.
        UniqueConstraint("entity_id", name="uq_company_entity_id"),
        # CIN is the registrar's identifier. Where we have it, it is unique.
        Index("ix_company_cin", "cin", unique=True, postgresql_where=text("cin IS NOT NULL")),
        Index("ix_company_domain", "domain", postgresql_where=text("domain IS NOT NULL")),
        Index("ix_company_sector", "sector", postgresql_using="gist"),
        Index("ix_company_search", "search", postgresql_using="gin"),
        # §9.2 Result 5: halfvec storage costs 0.000 recall, so the index is
        # built on the half-precision column rather than on a float4 copy.
        Index(
            "ix_company_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "halfvec_cosine_ops"},
        ),
        # A vector and the digest of the text it was built from are present
        # together or not at all; otherwise a half-written row reads as fresh
        # and the sweep skips it forever (migration 0006).
        CheckConstraint(
            "(embedding IS NULL) = (embedded_digest IS NULL)", name="embedded_digest_paired"
        ),
        # The stale queue, as an index: the nightly sweep costs O(stale)
        # rather than a sequential scan over the corpus.
        Index(
            "ix_company_embed_stale",
            "company_id",
            postgresql_where=text(
                "embedding IS NULL OR embedded_digest IS DISTINCT FROM embed_digest"
            ),
        ),
        CheckConstraint("sector IS NULL OR nlevel(sector) <= 3", name="sector_depth"),
        # ADR-0001: `sector` must be a path the taxonomy actually contains.
        # A foreign key is the cheapest place to catch an extractor inventing
        # `fintech.lending.msme`, and it catches it on write rather than in a
        # query that silently returns nothing.
        ForeignKeyConstraint(
            ["sector"], ["sector_node.path"], onupdate="CASCADE", name="fk_company_sector"
        ),
    )


class Person(Base):
    """A person we may write to. `public_role` only — nothing inferred."""

    __tablename__ = "person"

    person_id: Mapped[str] = _uuid_pk("person_id")
    entity_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("entity.entity_id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    public_role: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (UniqueConstraint("entity_id", name="uq_person_entity_id"),)


class Affiliation(Base):
    """Person at company, in valid time. §7.3's currency rule applies."""

    __tablename__ = "affiliation"

    person_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("person.person_id", ondelete="CASCADE"), primary_key=True
    )
    company_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("company.company_id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(Text, primary_key=True)
    valid_from: Mapped[str] = mapped_column(Date, nullable=False)
    valid_to: Mapped[str | None] = mapped_column(Date)

    __table_args__ = (
        CheckConstraint("valid_to IS NULL OR valid_to >= valid_from", name="valid_range"),
        Index("ix_affiliation_current", "company_id", postgresql_where=text("valid_to IS NULL")),
    )


class Source(Base):
    """Where a fact came from, and whether we were allowed to fetch it."""

    __tablename__ = "source"

    source_id: Mapped[str] = _uuid_pk("source_id")
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    fetched_at: Mapped[str] = _now()
    # §0.4: no scraping against terms of service. This column is the record
    # that the check happened, per fetch, and it is NOT NULL on purpose.
    robots_ok: Mapped[bool] = mapped_column(Boolean, nullable=False)
    evidence_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    __table_args__ = (Index("ix_source_url_fetched_at", "url", "fetched_at"),)


class RawDocument(Base):
    """The fetched bytes. 30-day retention (§9.7), enforced by the `retain` job."""

    __tablename__ = "raw_document"

    doc_id: Mapped[str] = _uuid_pk("doc_id")
    source_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("source.source_id", ondelete="CASCADE"), nullable=False
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    fetched_at: Mapped[str] = _now()

    __table_args__ = (Index("ix_raw_document_fetched_at", "fetched_at"),)


class Fact(Base):
    """The ledger — bitemporal, content-addressed, append-only (§7.3).

    Nothing here is ever UPDATEd except `retracted_at`. A changed claim is a
    retraction plus a new assertion, which is what lets S6 reconstruct exactly
    what was known at the moment a letter was written.
    """

    __tablename__ = "fact"

    fact_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    subject_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("entity.entity_id", ondelete="CASCADE"), nullable=False
    )
    predicate: Mapped[str] = mapped_column(Text, nullable=False)
    object_json: Mapped[dict] = mapped_column(JSONB, nullable=False)

    valid_from: Mapped[str] = mapped_column(Date, nullable=False)
    valid_to: Mapped[str | None] = mapped_column(Date)

    asserted_at: Mapped[str] = _now()
    retracted_at: Mapped[str | None] = mapped_column(DateTime(timezone=True))

    source_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("source.source_id"), nullable=False
    )
    extractor: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float] = mapped_column(REAL, nullable=False)
    # §7.3 "Must not degrade": a fact without the exact text it came from
    # cannot be bound to a sentence, and an unbound sentence cannot be sent.
    evidence_span: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    __table_args__ = (
        CheckConstraint("valid_to IS NULL OR valid_to >= valid_from", name="valid_range"),
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="confidence_range"),
        Index(
            "ix_fact_live",
            "subject_id",
            "predicate",
            postgresql_where=text("retracted_at IS NULL AND valid_to IS NULL"),
        ),
        Index(
            "ix_fact_asof",
            "subject_id",
            "valid_from",
            "valid_to",
            postgresql_where=text("retracted_at IS NULL"),
        ),
    )


class SurvivorshipRule(Base):
    """How two sources disagreeing about one predicate is resolved (§7.3)."""

    __tablename__ = "survivorship_rule"

    predicate: Mapped[str] = mapped_column(Text, primary_key=True)
    strategy: Mapped[str] = mapped_column(Text, nullable=False)
    tier_order: Mapped[list[str] | None] = mapped_column(ARRAY(Text))

    __table_args__ = (
        CheckConstraint(
            "strategy IN ('most_recent','highest_tier','most_specific','manual')",
            name="strategy",
        ),
        CheckConstraint(
            "strategy <> 'highest_tier' OR tier_order IS NOT NULL",
            name="tier_order_required",
        ),
    )


class EmailCandidate(Base):
    """A possible address and the evidence for it (§21; M2's six statuses)."""

    __tablename__ = "email_candidate"

    id: Mapped[str] = _uuid_pk("id")
    person_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("person.person_id", ondelete="CASCADE"), nullable=False
    )
    address: Mapped[str] = mapped_column(Text, nullable=False)
    address_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    pattern: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float] = mapped_column(REAL, nullable=False)
    mx_ok: Mapped[bool | None] = mapped_column(Boolean)
    domain_catch_all: Mapped[bool | None] = mapped_column(Boolean)
    found_via: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_url: Mapped[str | None] = mapped_column(Text)
    last_checked_at: Mapped[str | None] = mapped_column(DateTime(timezone=True))
    bounced_at: Mapped[str | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("person_id", "address_sha256", name="uq_email_candidate_person_id"),
        CheckConstraint(
            "status IN ('confirmed','inferred','guessed','unverifiable','suppressed','bounced')",
            name="status",
        ),
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="confidence_range"),
        # A `confirmed` address must name the artefact it came from — M2's exit
        # test is tracing one back, and a confirmation with no URL cannot be.
        CheckConstraint(
            "status <> 'confirmed' OR evidence_url IS NOT NULL",
            name="confirmed_needs_evidence",
        ),
        Index("ix_email_candidate_status", "status"),
    )


class EmailPattern(Base):
    """Per-domain address pattern priors, and what bounced (§21)."""

    __tablename__ = "email_pattern"

    domain: Mapped[str] = mapped_column(Text, primary_key=True)
    pattern: Mapped[str] = mapped_column(Text, primary_key=True)
    weight: Mapped[float] = mapped_column(REAL, nullable=False, server_default=text("0"))
    observed_bounces: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))


class Suppression(Base):
    """Global, and it outlives the account that triggered it (§11.1, §11.11).

    An address hash **or** a domain, never both — §11.5.
    """

    __tablename__ = "suppression"

    suppression_id: Mapped[str] = _uuid_pk("suppression_id")
    address_sha256: Mapped[str | None] = mapped_column(String(64))
    domain: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = _now()

    __table_args__ = (
        CheckConstraint("num_nonnulls(address_sha256, domain) = 1", name="address_xor_domain"),
        CheckConstraint(
            "reason IN ('unsubscribe','bounce','complaint','erasure','manual')", name="reason"
        ),
        Index(
            "ix_suppression_address_sha256",
            "address_sha256",
            unique=True,
            postgresql_where=text("address_sha256 IS NOT NULL"),
        ),
        Index(
            "ix_suppression_domain",
            "domain",
            unique=True,
            postgresql_where=text("domain IS NOT NULL"),
        ),
    )


# ════════════════════════════════════════════════════════════════════════
# 2 — Per user (row-level security on user_id, asserted in CI at M4)
# ════════════════════════════════════════════════════════════════════════


class AppUser(Base):
    __tablename__ = "app_user"

    user_id: Mapped[str] = _uuid_pk("user_id")
    email: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str | None] = mapped_column(Text)
    # §11.6: IANA zone on the user, UTC scheduling, recipient zone from
    # company.hq_timezone.
    timezone: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'UTC'"))
    role: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'user'"))
    created_at: Mapped[str] = _now()
    deleted_at: Mapped[str | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_app_user_email", "email", unique=True, postgresql_where=text("deleted_at IS NULL")),
        CheckConstraint("role IN ('user','admin')", name="role"),
    )


class LoginToken(Base):
    """A magic link, as a hash. §11.2, and ADR-0005 for why it is ours.

    No password is chosen, stored, hashed, reset or leaked — §11.2's decision
    is unchanged. What is stored is `sha256` of a token that exists exactly
    once, in the link that was sent, so a database dump yields no usable
    credential.

    Keyed on the **email** rather than on a user id: §11.2's sign-in is also
    the sign-up, and the `app_user` row may not exist when the link is issued.
    """

    __tablename__ = "login_token"

    token_sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = _now()
    expires_at: Mapped[str] = mapped_column(DateTime(timezone=True), nullable=False)
    #: Single-use, enforced in the `UPDATE` that consumes it so two requests
    #: racing on one link cannot both win.
    consumed_at: Mapped[str | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("expires_at > created_at", name="expiry_future"),
        Index("ix_login_token_email", "email"),
        Index(
            "ix_login_token_expires_at",
            "expires_at",
            postgresql_where=text("consumed_at IS NULL"),
        ),
    )


class UserSession(Base):
    """A session, as a hash. Revoked rather than deleted.

    §11.8's forensics and §9.10's audit log both need to be able to read back
    *when* a session ended, which a `DELETE` destroys.
    """

    __tablename__ = "user_session"

    session_sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("app_user.user_id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[str] = _now()
    expires_at: Mapped[str] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[str | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[str | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("expires_at > created_at", name="expiry_future"),
        Index(
            "ix_user_session_user_id",
            "user_id",
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )


class Profile(Base):
    """`version` is the invalidation handle (Appendix B note 1)."""

    __tablename__ = "profile"

    profile_id: Mapped[str] = _uuid_pk("profile_id")
    user_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("app_user.user_id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    resume_ref: Mapped[str | None] = mapped_column(Text)
    facts: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    preferences: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    voice: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    constraints: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    updated_at: Mapped[str] = _now()

    __table_args__ = (
        UniqueConstraint("user_id", "version", name="uq_profile_user_id"),
        CheckConstraint("version >= 1", name="version_positive"),
    )


class UserSetting(Base):
    __tablename__ = "user_setting"

    user_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("app_user.user_id", ondelete="CASCADE"), primary_key=True
    )
    send_days: Mapped[list[int]] = mapped_column(
        ARRAY(SmallInteger), nullable=False, server_default=text("'{1,2,3,4,5}'::smallint[]")
    )
    send_window: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'09:00-17:00'")
    )
    daily_target: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("10"))
    signature: Mapped[str | None] = mapped_column(Text)
    never_mention: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    updated_at: Mapped[str] = _now()

    __table_args__ = (
        CheckConstraint("daily_target >= 0 AND daily_target <= 100", name="daily_target_range"),
    )


class Template(Base):
    """§11.6. The slot whitelist lives in code; this holds only the body."""

    __tablename__ = "template"

    template_id: Mapped[str] = _uuid_pk("template_id")
    user_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("app_user.user_id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))

    __table_args__ = (
        Index(
            "ix_template_user_id_kind",
            "user_id",
            "kind",
            unique=True,
            postgresql_where=text("is_default"),
        ),
    )


class Mailbox(Base):
    """The refresh token is encrypted at rest; `token_nonce` is its IV (§9.5)."""

    __tablename__ = "mailbox"

    mailbox_id: Mapped[str] = _uuid_pk("mailbox_id")
    user_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("app_user.user_id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    address: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str | None] = mapped_column(Text)
    refresh_token: Mapped[bytes | None] = mapped_column(LargeBinary)
    token_nonce: Mapped[bytes | None] = mapped_column(LargeBinary)
    scopes: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'connected'"))
    daily_cap: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("5"))
    warmup_day: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("1"))
    history_id: Mapped[int | None] = mapped_column(BigInteger)
    last_polled_at: Mapped[str | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("user_id", "provider", "address", name="uq_mailbox_user_id"),
        CheckConstraint("provider IN ('gmail','smtp')", name="provider"),
        CheckConstraint("status IN ('connected','revoked','error')", name="status"),
        # Encrypted token and its nonce are present together or not at all.
        CheckConstraint("(refresh_token IS NULL) = (token_nonce IS NULL)", name="token_nonce_paired"),
    )


class CandidateScore(Base):
    """Staled by `profile.version` (Appendix B note 1)."""

    __tablename__ = "candidate_score"

    user_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("app_user.user_id", ondelete="CASCADE"), primary_key=True
    )
    person_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("person.person_id", ondelete="CASCADE"), primary_key=True
    )
    profile_version: Mapped[int] = mapped_column(Integer, primary_key=True)
    fit: Mapped[float] = mapped_column(REAL, nullable=False)
    warrant: Mapped[float] = mapped_column(REAL, nullable=False)
    receptivity: Mapped[float] = mapped_column(REAL, nullable=False)
    computed_at: Mapped[str] = _now()

    __table_args__ = (
        CheckConstraint(
            "fit >= 0 AND fit <= 1 AND warrant >= 0 AND warrant <= 1 "
            "AND receptivity >= 0 AND receptivity <= 1",
            name="axes_range",
        ),
    )


class Draft(Base):
    __tablename__ = "draft"

    draft_id: Mapped[str] = _uuid_pk("draft_id")
    user_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("app_user.user_id", ondelete="CASCADE"), nullable=False
    )
    person_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("person.person_id", ondelete="CASCADE"), nullable=False
    )
    profile_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("profile.profile_id"), nullable=False
    )
    state: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'generating'"))
    model: Mapped[str] = mapped_column(Text, nullable=False)
    #: docs/06 generates it separately from the body, with its own rules.
    #: Nullable because a Don't-Send refusal is a draft with neither.
    subject: Mapped[str | None] = mapped_column(Text)
    #: §7.9's "stored with its inputs" — the selection report of docs/06 ①,
    #: including the facts considered and not used. Not recomputable at review
    #: time: the ledger has moved on. Migration 0008.
    evidence: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    #: docs/06's two-strikes rule, as a column rather than as a loop variable.
    regenerations: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, server_default=text("0")
    )
    created_at: Mapped[str] = _now()

    __table_args__ = (
        CheckConstraint(
            "state IN ('generating','gating','review','approved','held','rejected','sent')",
            name="state",
        ),
        CheckConstraint("regenerations >= 0 AND regenerations <= 2", name="regenerations_range"),
        Index("ix_draft_user_id_state", "user_id", "state"),
        # M11, §11.7's lifetime cap. The cap counts outbox rows per *person*
        # across every user, so this is the one index on `draft` that is
        # deliberately **not** led by `user_id` — a per-user prefix would make
        # it useless to a platform-wide count. Migration 0012 says why it is
        # not a denormalised counter instead.
        Index("ix_draft_person_id", "person_id"),
        Index(
            "ix_draft_user_id_profile_id",
            "user_id",
            "profile_id",
            postgresql_where=text("state IN ('generating','gating','review','held')"),
        ),
    )


class DraftSentence(Base):
    __tablename__ = "draft_sentence"

    draft_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("draft.draft_id", ondelete="CASCADE"), primary_key=True
    )
    ordinal: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    text_: Mapped[str] = mapped_column("text", Text, nullable=False)


class DraftBinding(Base):
    """The chain that is the product (§7.3, §11.14).

    A sentence with no binding cannot be sent. The span is into the sentence, so
    §11.8's correction path can quote exactly what was claimed.
    """

    __tablename__ = "draft_binding"

    draft_id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True)
    ordinal: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    fact_id: Mapped[str] = mapped_column(String(64), ForeignKey("fact.fact_id"), primary_key=True)
    span_start: Mapped[int] = mapped_column(Integer, nullable=False)
    span_end: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        # Composite FK: a binding points at a sentence that exists, not merely
        # at a draft that does. Cascades with the sentence.
        ForeignKeyConstraint(
            ["draft_id", "ordinal"],
            ["draft_sentence.draft_id", "draft_sentence.ordinal"],
            ondelete="CASCADE",
            name="fk_draft_binding_sentence",
        ),
        CheckConstraint("span_end > span_start AND span_start >= 0", name="span_order"),
    )


class GateResult(Base):
    """One row per gate per draft (§7.9) — the audit of why a letter did or did
    not go out, `duration_ms` included. G13 says every timing figure in the
    blueprint is a budget; this column is where the measurements come from."""

    __tablename__ = "gate_result"

    draft_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("draft.draft_id", ondelete="CASCADE"), primary_key=True
    )
    gate: Mapped[str] = mapped_column(Text, primary_key=True)
    outcome: Mapped[str] = mapped_column(Text, nullable=False)
    score: Mapped[float | None] = mapped_column(REAL)
    threshold: Mapped[float | None] = mapped_column(REAL)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    #: The offending span, the blocklist hit, the sentence that failed
    #: entailment — and the provider that returned the verdict, without which a
    #: G8 score is not interpretable (§8.11). Migration 0008.
    detail: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )

    __table_args__ = (CheckConstraint("outcome IN ('pass','reject','abstain')", name="outcome"),)


class Outbox(Base):
    """The transactional outbox (§7.10). `idempotency_key` is the whole design:
    a retry after an ambiguous SMTP response must not send twice."""

    __tablename__ = "outbox"

    outbox_id: Mapped[str] = _uuid_pk("outbox_id")
    user_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("app_user.user_id", ondelete="CASCADE"), nullable=False
    )
    mailbox_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("mailbox.mailbox_id"), nullable=False
    )
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False)
    draft_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("draft.draft_id"), nullable=False
    )
    recipient: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'queued'"))
    lease_until: Mapped[str | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"))
    provider_msg_id: Mapped[str | None] = mapped_column(Text)
    rfc_message_id: Mapped[str | None] = mapped_column(Text)
    thread_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False), ForeignKey("thread.thread_id", ondelete="SET NULL")
    )
    unsubscribe_token: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = _now()

    # ── M8 (migration 0009). Each one is justified there, column by column.
    #: The rendered message. The idempotency key is a hash of this body, so the
    #: bytes that were hashed are the bytes that are sent (§7.10).
    payload: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    last_error: Mapped[str | None] = mapped_column(Text)
    #: The soft-bounce ladder needs to be able to say *later*.
    not_before: Mapped[str] = _now()
    #: Distinct from `created_at`: the per-domain bucket and §11.9's reply rate
    #: are both windows over the moment of delivery, not of approval.
    sent_at: Mapped[str | None] = mapped_column(DateTime(timezone=True))
    bounce_class: Mapped[str | None] = mapped_column(Text)
    #: RFC 3463's enhanced code, kept as the evidence the class was derived
    #: from. A taxonomy whose inputs are discarded cannot be re-derived.
    dsn_status: Mapped[str | None] = mapped_column(Text)
    #: Generated, for the reason §7.6 gave for `company.search`: a derived
    #: value a writer can forget is one that is wrong in production.
    recipient_domain: Mapped[str | None] = mapped_column(
        Text, Computed("lower(split_part(recipient, '@', 2))", persisted=True)
    )

    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_outbox_idempotency_key"),
        UniqueConstraint("unsubscribe_token", name="uq_outbox_unsubscribe_token"),
        # Migration 0013 added `withdrawn`: the sender took an approval back
        # while the row was still `queued` (docs/23 P1.9).
        CheckConstraint(
            "state IN ('queued','leased','sent','bounced','suppressed','uncertain','failed',"
            "'withdrawn')",
            name="state",
        ),
        CheckConstraint(
            "bounce_class IS NULL OR bounce_class IN ('hard_user','hard_domain',"
            "'soft_mailbox','soft_greylist','block_reputation','complaint')",
            name="bounce_class",
        ),
        # §9.3 dashboard number 6: `uncertain` must be zero. This index makes
        # asking that question free.
        Index("ix_outbox_created_at", "created_at", postgresql_where=text("state = 'uncertain'")),
        Index("ix_outbox_state", "state", "created_at"),
        # M11: the other half of the lifetime cap's join. Nothing came at
        # `outbox` by `draft_id` until the cap asked which rows belong to a
        # given person's drafts.
        Index("ix_outbox_draft_id", "draft_id"),
        # M8's two questions: what may be claimed now, and how much has gone to
        # this domain lately.
        Index(
            "ix_outbox_ready",
            "not_before",
            "outbox_id",
            postgresql_where=text("state IN ('queued','leased')"),
        ),
        Index(
            "ix_outbox_domain_sent",
            "recipient_domain",
            "sent_at",
            postgresql_where=text("sent_at IS NOT NULL"),
        ),
    )


class Thread(Base):
    __tablename__ = "thread"

    thread_id: Mapped[str] = _uuid_pk("thread_id")
    user_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("app_user.user_id", ondelete="CASCADE"), nullable=False
    )
    person_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("person.person_id", ondelete="CASCADE"), nullable=False
    )
    provider_thread_id: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'open'"))
    last_event_at: Mapped[str] = _now()
    # ── M9 (migration 0010). §11.4's `not_now` action is "extract any stated
    #: timeframe → snooze and resurface", and four states with no timestamp
    #: could express neither half of it.
    snooze_until: Mapped[str | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(
            "state IN ('open','replied','snoozed','closed','bounced')", name="state"
        ),
        Index("ix_thread_user_id_state", "user_id", "state"),
        Index("ix_thread_snoozed", "snooze_until", postgresql_where=text("state = 'snoozed'")),
    )


class Message(Base):
    __tablename__ = "message"

    message_id: Mapped[str] = _uuid_pk("message_id")
    thread_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("thread.thread_id", ondelete="CASCADE"), nullable=False
    )
    direction: Mapped[str] = mapped_column(Text, nullable=False)
    rfc_message_id: Mapped[str | None] = mapped_column(Text)
    in_reply_to: Mapped[str | None] = mapped_column(Text)
    body_text: Mapped[str | None] = mapped_column(Text)
    classification: Mapped[str | None] = mapped_column(Text)
    received_at: Mapped[str] = _now()

    # ── M9 (migration 0010). Each is argued there, column by column.
    #: `In-Reply-To` alone is not enough: a client that rewrites it on a
    #: forward still carries the original id here, and §11.4 threads on both
    #: and never on the subject line.
    references_header: Mapped[str | None] = mapped_column(Text)
    #: Who replied — not derivable from the thread, which names the person we
    #: wrote *to*. `wrong_person` and `referral` are the two classes whose
    #: whole content is that those are different.
    from_address: Mapped[str | None] = mapped_column(Text)
    #: The provider's own id, uniquely indexed. This is what makes a
    #: re-delivered `historyId` page a no-op instead of a second referral.
    provider_msg_id: Mapped[str | None] = mapped_column(Text)
    #: G23 in three columns: which classifier, how sure, and when. Without
    #: them M9 produces labels and no way to ever score them.
    classifier: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(REAL)
    classified_at: Mapped[str | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("direction IN ('outbound','inbound')", name="direction"),
        # §11.4's seven classes, plus the two of migration 0001's that §11.4
        # lacks and the poll still needs — `bounce` (a DSN arrives in the
        # mailbox) and `unclear` (the classifier must be able to abstain,
        # because G23 has no eval set and a model with no abstention turns
        # unmeasured accuracy into confident wrong labels). Migration 0010
        # renamed three of 0001's to §11.4's names and says why.
        CheckConstraint(
            "classification IS NULL OR classification IN "
            "('interested','not_now','referral','wrong_person','rejection',"
            "'auto_reply','unsubscribe','bounce','unclear')",
            name="classification",
        ),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="confidence_range",
        ),
        Index(
            "ix_message_rfc_message_id",
            "rfc_message_id",
            postgresql_where=text("rfc_message_id IS NOT NULL"),
        ),
        Index(
            "ix_message_provider_msg_id",
            "provider_msg_id",
            unique=True,
            postgresql_where=text("provider_msg_id IS NOT NULL"),
        ),
        Index("ix_message_thread_received", "thread_id", "received_at"),
    )


class OutreachEvent(Base):
    __tablename__ = "outreach_event"

    event_id: Mapped[str] = _uuid_pk("event_id")
    user_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("app_user.user_id", ondelete="CASCADE"), nullable=False
    )
    draft_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False), ForeignKey("draft.draft_id"))
    person_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False), ForeignKey("person.person_id"))
    type: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    occurred_at: Mapped[str] = _now()

    __table_args__ = (Index("ix_outreach_event_user_id_occurred_at", "user_id", "occurred_at"),)


class ProductEvent(Base):
    """§11.9. First-party; nothing leaves the database."""

    __tablename__ = "product_event"

    event_id: Mapped[str] = _uuid_pk("event_id")
    user_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False), ForeignKey("app_user.user_id", ondelete="SET NULL")
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    at: Mapped[str] = _now()

    __table_args__ = (Index("ix_product_event_name_at", "name", "at"),)


# ════════════════════════════════════════════════════════════════════════
# 3 — Control plane and audit (platform-owned)
# ════════════════════════════════════════════════════════════════════════


class WorkItem(Base):
    """One row per unit of work (§7.11) — the only way stages talk (§7.1).

    `dedupe_key` is what makes enqueueing idempotent, which is what lets
    `/tick` be called twice safely (ADR-0002, consequence 1).
    """

    __tablename__ = "work_item"

    work_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    subject_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    user_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False), ForeignKey("app_user.user_id", ondelete="CASCADE")
    )
    priority: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("5"))
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    state: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'ready'"))
    lease_until: Mapped[str | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"))
    not_before: Mapped[str] = _now()
    dedupe_key: Mapped[str | None] = mapped_column(Text)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = _now()
    finished_at: Mapped[str | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("dedupe_key", name="uq_work_item_dedupe_key"),
        CheckConstraint("state IN ('ready','leased','done','failed')", name="state"),
        CheckConstraint("priority >= 1 AND priority <= 9", name="priority_range"),
        # A leased row has a lease; a ready row does not. Without this, "the
        # lease expired" and "the lease was never set" look the same.
        CheckConstraint(
            "(state = 'leased') = (lease_until IS NOT NULL)", name="lease_matches_state"
        ),
        # §7.11's claim query reads exactly this index.
        Index(
            "ix_work_item_kind",
            "kind",
            "priority",
            "not_before",
            postgresql_where=text("state = 'ready'"),
        ),
        # Expired-lease recovery scans this one.
        Index("ix_work_item_lease_until", "lease_until", postgresql_where=text("state = 'leased'")),
    )


class IngestWatermark(Base):
    """Per-source cursor and backoff (§7.4). §9.4 pages on >24 h of failure."""

    __tablename__ = "ingest_watermark"

    source_key: Mapped[str] = mapped_column(Text, primary_key=True)
    # §7.4 specifies `cursor jsonb NOT NULL` — "etag, last_modified, last_id,
    # page". A text column can hold one of those four; a source that resumes
    # needs all of them at once, and a conditional GET needs two.
    cursor: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    #: §7.4 carries `last_run_at` beside `last_success_at`, and the pair is the
    #: point: a source that has run every hour and succeeded once is a failing
    #: source, and with only the second column it looks like a slow one.
    last_run_at: Mapped[str | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[str | None] = mapped_column(DateTime(timezone=True))
    backoff_until: Mapped[str | None] = mapped_column(DateTime(timezone=True))
    consecutive_failures: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )


class QuotaLedger(Base):
    """One ledger, two scopes (Appendix B note 2).

    `user_id IS NULL` means a platform resource (Groq tokens, GitHub API); a
    value means a user resource (sends). One admission rule (§7.11).
    """

    __tablename__ = "quota_ledger"

    resource: Mapped[str] = mapped_column(Text, primary_key=True)
    # A nullable column cannot sit in a primary key, so the scope is carried by
    # a non-null surrogate and `user_id` stays nullable exactly as specified.
    user_scope: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text(f"'{PLATFORM_SCOPE}'"),
    )
    user_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False), ForeignKey("app_user.user_id", ondelete="CASCADE")
    )
    window_start: Mapped[str] = mapped_column(DateTime(timezone=True), primary_key=True)
    used: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    limit_val: Mapped[int] = mapped_column(BigInteger, nullable=False)

    __table_args__ = (
        CheckConstraint("used >= 0 AND limit_val >= 0", name="non_negative"),
        CheckConstraint(
            f"user_scope = coalesce(user_id, '{PLATFORM_SCOPE}'::uuid)",
            name="user_scope_matches",
        ),
    )


class AuditLog(Base):
    """Append-only, no DELETE grant (Appendix B note 4, §9.10).

    It is the evidence an erasure was honoured. An audit log a service account
    can prune is not evidence, so the grant is revoked in the migration rather
    than left to policy.
    """

    __tablename__ = "audit_log"

    audit_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # Deliberately NOT a foreign key: §11.11 keeps audit rows after DELETE /me,
    # reduced to a hashed subject. An FK would cascade away the evidence that
    # the deletion happened.
    user_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    actor: Mapped[str] = mapped_column(Text, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    subject: Mapped[str | None] = mapped_column(Text)
    trace_id: Mapped[str | None] = mapped_column(Text)
    at: Mapped[str] = _now()

    __table_args__ = (
        # §9.10: these and nothing else. Reads of ordinary data are not logged,
        # because an audit log that records everything is one nobody reads.
        CheckConstraint(
            "action IN ('send','approve','mailbox_connect','mailbox_revoke','erasure',"
            "'forensics_view','sending_setting_change','retention_delete',"
            # `referral_recorded` was added to the database by migration 0010
            # and **not** to this mirror, which is the defect M10 found: this
            # file forbade a verb `replies.referral` writes, and nothing
            # noticed because the Appendix B diff reflects the live database
            # rather than comparing it to this file.
            # `tests/test_m10_audit_vocabulary.py` now compares the two.
            "'login','export','account_delete','er_decision','unsubscribe',"
            "'profile_correction','send_blocked','referral_recorded')",
            name="action",
        ),
        Index("ix_audit_log_user_id_at", "user_id", "at"),
        Index("ix_audit_log_action_at", "action", "at"),
    )


class SectorNode(Base):
    """The seeded taxonomy (ADR-0001). A table rather than a constant, so a
    `sector` value can be checked against it and a bad path fails on write."""

    __tablename__ = "sector_node"

    path: Mapped[str] = mapped_column(LTree, primary_key=True)
    label: Mapped[str] = mapped_column(Text, nullable=False)
    depth: Mapped[int] = mapped_column(SmallInteger, nullable=False)

    __table_args__ = (
        CheckConstraint("depth >= 1 AND depth <= 3 AND depth = nlevel(path)", name="depth_matches"),
    )


# ════════════════════════════════════════════════════════════════════════
# M10 — operate. Migration 0011.
# ════════════════════════════════════════════════════════════════════════


class PersonTombstone(Base):
    """§9.6's erasure record. **Shared corpus**, because it guards `person`.

    One hash and no personal data: `sha256(company_id || 0x1f || person_key(name))`,
    which is the identity `corpus.find_person_at_company` resolves on (rows
    written before P3.5 hold `lower(name)`; `ops.erase` reads both). Migration 0011 has
    the argument for why the name, the company and the address are all absent —
    a tombstone that recorded what was erased would be a second copy of it.
    """

    __tablename__ = "person_tombstone"

    tombstone_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), primary_key=True, server_default=text("gen_random_uuid()")
    )
    identity_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    requested_via: Mapped[str] = mapped_column(Text, nullable=False)
    erased_at: Mapped[str] = _now()
    #: Per-table counts of what the cascade removed. The only evidence left
    #: that the erasure did anything, since the rows it counts are gone.
    removed: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))

    __table_args__ = (
        # Unique, so a second request for the same person is idempotent rather
        # than a 500 on a route a stranger can call.
        UniqueConstraint("identity_sha256", name="uq_person_tombstone_identity"),
        CheckConstraint(
            "requested_via IN ('capability','operator','drill')", name="requested_via"
        ),
    )


class AlertEvent(Base):
    """§9.4's four conditions, as episodes. **Platform-owned.**

    An episode rather than a reading: a condition that is true for a week is
    one thing that happened, not 504 of them. The partial unique index is what
    enforces that, so two racing evaluators produce one episode and an error
    rather than two episodes and no error.
    """

    __tablename__ = "alert_event"

    alert_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    alert_key: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'firing'"))
    #: Which reader saw it. `tick_stale` cannot be observed from inside a tick,
    #: so this column is the shape of that asymmetry (`margin.ops.alerts`).
    observed_by: Mapped[str] = mapped_column(Text, nullable=False)
    detail: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    opened_at: Mapped[str] = _now()
    closed_at: Mapped[str | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(
            "alert_key IN ('reputation_block','uncertain_outbox','tick_stale','source_failing')",
            name="key",
        ),
        CheckConstraint("severity IN ('critical','high','medium')", name="severity"),
        CheckConstraint("state IN ('firing','resolved')", name="state"),
        CheckConstraint("observed_by IN ('tick','reader','drill')", name="observed_by"),
        # A resolved episode has an end and a firing one does not. Without
        # this, every duration query is silently wrong on one row.
        CheckConstraint(
            "(state = 'resolved') = (closed_at IS NOT NULL)", name="closed_matches_state"
        ),
        Index(
            "ux_alert_event_one_open_per_key",
            "alert_key",
            unique=True,
            postgresql_where=text("state = 'firing'"),
        ),
        Index("ix_alert_event_opened_at", "opened_at"),
    )
