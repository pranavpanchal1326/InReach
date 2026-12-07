"""appendix b — the schema of record

Revision ID: 0001
Revises: 
Create Date: 2026-12-07 00:39:07.380754

Forward-only (§11.13). Once this file has run anywhere it is never edited;
a correction is a new migration. `downgrade()` therefore raises.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
import margin.types
import pgvector.sqlalchemy

revision: str = '0001'
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: ADR-0001's tree, frozen at this revision.
SECTOR_PATHS = (
    'fintech',
    'fintech.payments',
    'fintech.payments.gateway',
    'fintech.payments.upi',
    'fintech.payments.cards',
    'fintech.payments.crossborder',
    'fintech.payments.pos',
    'fintech.lending',
    'fintech.lending.sme',
    'fintech.lending.consumer',
    'fintech.lending.bnpl',
    'fintech.lending.supplychain',
    'fintech.lending.embedded',
    'fintech.wealth',
    'fintech.wealth.broking',
    'fintech.wealth.mutualfunds',
    'fintech.wealth.advisory',
    'fintech.wealth.digitalassets',
    'fintech.insurtech',
    'fintech.insurtech.distribution',
    'fintech.insurtech.claims',
    'fintech.insurtech.embedded',
    'fintech.banking',
    'fintech.banking.neobank',
    'fintech.banking.corebanking',
    'fintech.banking.prepaid',
    'fintech.regtech',
    'fintech.regtech.kyc',
    'fintech.regtech.aml',
    'fintech.regtech.fraud',
    'fintech.regtech.tax',
    'commerce',
    'commerce.marketplace',
    'commerce.marketplace.horizontal',
    'commerce.marketplace.vertical',
    'commerce.marketplace.resale',
    'commerce.marketplace.social',
    'commerce.d2c',
    'commerce.d2c.beauty',
    'commerce.d2c.apparel',
    'commerce.d2c.food',
    'commerce.d2c.home',
    'commerce.d2c.health',
    'commerce.enablement',
    'commerce.enablement.storefront',
    'commerce.enablement.checkout',
    'commerce.enablement.returns',
    'commerce.enablement.loyalty',
    'commerce.quickcommerce',
    'commerce.quickcommerce.grocery',
    'commerce.quickcommerce.pharmacy',
    'commerce.quickcommerce.meals',
    'commerce.b2b',
    'commerce.b2b.retailtech',
    'commerce.b2b.wholesale',
    'commerce.b2b.procurement',
    'saas',
    'saas.gtm',
    'saas.gtm.crm',
    'saas.gtm.salesengagement',
    'saas.gtm.marketing',
    'saas.gtm.support',
    'saas.people',
    'saas.people.hiring',
    'saas.people.payroll',
    'saas.people.engagement',
    'saas.people.learning',
    'saas.finance',
    'saas.finance.accounting',
    'saas.finance.spend',
    'saas.finance.billing',
    'saas.finance.treasury',
    'saas.ops',
    'saas.ops.workflow',
    'saas.ops.documents',
    'saas.ops.scheduling',
    'saas.ops.fieldservice',
    'saas.vertical',
    'saas.vertical.clinics',
    'saas.vertical.schools',
    'saas.vertical.restaurants',
    'saas.vertical.salons',
    'saas.vertical.legal',
    'saas.vertical.property',
    'devtools',
    'devtools.infra',
    'devtools.infra.compute',
    'devtools.infra.database',
    'devtools.infra.observability',
    'devtools.infra.cicd',
    'devtools.dx',
    'devtools.dx.api',
    'devtools.dx.testing',
    'devtools.dx.documentation',
    'devtools.dx.lowcode',
    'devtools.security',
    'devtools.security.appsec',
    'devtools.security.secrets',
    'devtools.security.identity',
    'devtools.security.compliance',
    'devtools.data',
    'devtools.data.pipelines',
    'devtools.data.warehouse',
    'devtools.data.catalog',
    'devtools.data.bi',
    'ai',
    'ai.infra',
    'ai.infra.inference',
    'ai.infra.vectorstore',
    'ai.infra.orchestration',
    'ai.infra.evaluation',
    'ai.application',
    'ai.application.agents',
    'ai.application.copilots',
    'ai.application.search',
    'ai.application.voice',
    'ai.vision',
    'ai.vision.imaging',
    'ai.vision.inspection',
    'ai.vision.surveillance',
    'ai.speech',
    'ai.speech.transcription',
    'ai.speech.synthesis',
    'ai.speech.translation',
    'healthtech',
    'healthtech.care',
    'healthtech.care.teleconsult',
    'healthtech.care.clinics',
    'healthtech.care.diagnostics',
    'healthtech.care.homecare',
    'healthtech.pharma',
    'healthtech.pharma.epharmacy',
    'healthtech.pharma.discovery',
    'healthtech.pharma.trials',
    'healthtech.software',
    'healthtech.software.hospital',
    'healthtech.software.records',
    'healthtech.software.revenuecycle',
    'healthtech.wellness',
    'healthtech.wellness.fitness',
    'healthtech.wellness.mentalhealth',
    'healthtech.wellness.nutrition',
    'edtech',
    'edtech.k12',
    'edtech.k12.supplemental',
    'edtech.k12.school',
    'edtech.k12.assessment',
    'edtech.highered',
    'edtech.highered.testprep',
    'edtech.highered.admissions',
    'edtech.highered.campus',
    'edtech.upskilling',
    'edtech.upskilling.technology',
    'edtech.upskilling.finance',
    'edtech.upskilling.language',
    'edtech.upskilling.vocational',
    'edtech.infra',
    'edtech.infra.learning',
    'edtech.infra.proctoring',
    'edtech.infra.content',
    'logistics',
    'logistics.freight',
    'logistics.freight.trucking',
    'logistics.freight.rail',
    'logistics.freight.ocean',
    'logistics.freight.air',
    'logistics.lastmile',
    'logistics.lastmile.parcel',
    'logistics.lastmile.hyperlocal',
    'logistics.lastmile.returns',
    'logistics.warehousing',
    'logistics.warehousing.fulfilment',
    'logistics.warehousing.darkstores',
    'logistics.warehousing.robotics',
    'logistics.software',
    'logistics.software.transport',
    'logistics.software.visibility',
    'logistics.software.routing',
    'mobility',
    'mobility.passenger',
    'mobility.passenger.ridehailing',
    'mobility.passenger.bus',
    'mobility.passenger.rental',
    'mobility.electric',
    'mobility.electric.twowheeler',
    'mobility.electric.threewheeler',
    'mobility.electric.charging',
    'mobility.electric.battery',
    'mobility.fleet',
    'mobility.fleet.telematics',
    'mobility.fleet.leasing',
    'mobility.fleet.maintenance',
    'agritech',
    'agritech.inputs',
    'agritech.inputs.seeds',
    'agritech.inputs.agrochemicals',
    'agritech.inputs.equipment',
    'agritech.market',
    'agritech.market.procurement',
    'agritech.market.exports',
    'agritech.market.farmgate',
    'agritech.advisory',
    'agritech.advisory.agronomy',
    'agritech.advisory.remotesensing',
    'agritech.advisory.weather',
    'agritech.finance',
    'agritech.finance.credit',
    'agritech.finance.insurance',
    'agritech.finance.warehousereceipt',
    'media',
    'media.content',
    'media.content.streaming',
    'media.content.audio',
    'media.content.publishing',
    'media.content.news',
    'media.creator',
    'media.creator.tools',
    'media.creator.monetisation',
    'media.creator.commerce',
    'media.gaming',
    'media.gaming.casual',
    'media.gaming.skill',
    'media.gaming.esports',
    'media.gaming.studio',
    'media.adtech',
    'media.adtech.demand',
    'media.adtech.supply',
    'media.adtech.measurement',
    'infra',
    'infra.energy',
    'infra.energy.solar',
    'infra.energy.storage',
    'infra.energy.grid',
    'infra.energy.hydrogen',
    'infra.climate',
    'infra.climate.carbon',
    'infra.climate.waste',
    'infra.climate.water',
    'infra.climate.materials',
    'infra.manufacturing',
    'infra.manufacturing.electronics',
    'infra.manufacturing.automation',
    'infra.manufacturing.additive',
    'infra.manufacturing.textiles',
    'infra.deeptech',
    'infra.deeptech.space',
    'infra.deeptech.semiconductors',
    'infra.deeptech.robotics',
    'infra.deeptech.defence',
    'services',
    'services.talent',
    'services.talent.staffing',
    'services.talent.outsourcing',
    'services.talent.gig',
    'services.professional',
    'services.professional.legal',
    'services.professional.accounting',
    'services.professional.consulting',
    'services.property',
    'services.property.brokerage',
    'services.property.coliving',
    'services.property.construction',
    'services.property.proptech',
)


def upgrade() -> None:
    # Extensions first: `vector` carries halfvec(384) (§9.2 Result 5) and
    # `ltree` carries company.sector (ADR-0001). gen_random_uuid() is core
    # since PG13, so pgcrypto is deliberately not installed.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS ltree")

    op.create_table('app_user',
    sa.Column('user_id', sa.UUID(as_uuid=False), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('email', sa.Text(), nullable=False),
    sa.Column('display_name', sa.Text(), nullable=True),
    sa.Column('timezone', sa.Text(), server_default=sa.text("'UTC'"), nullable=False),
    sa.Column('role', sa.Text(), server_default=sa.text("'user'"), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("role IN ('user','admin')", name=op.f('ck_app_user_role')),
    sa.PrimaryKeyConstraint('user_id', name=op.f('pk_app_user'))
    )
    op.create_index('ix_app_user_email', 'app_user', ['email'], unique=True, postgresql_where=sa.text('deleted_at IS NULL'))
    op.create_table('audit_log',
    sa.Column('audit_id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('user_id', sa.UUID(as_uuid=False), nullable=True),
    sa.Column('actor', sa.Text(), nullable=False),
    sa.Column('action', sa.Text(), nullable=False),
    sa.Column('subject', sa.Text(), nullable=True),
    sa.Column('trace_id', sa.Text(), nullable=True),
    sa.Column('at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("action IN ('send','approve','mailbox_connect','mailbox_revoke','erasure','forensics_view','sending_setting_change','retention_delete')", name=op.f('ck_audit_log_action')),
    sa.PrimaryKeyConstraint('audit_id', name=op.f('pk_audit_log'))
    )
    op.create_index('ix_audit_log_action_at', 'audit_log', ['action', 'at'], unique=False)
    op.create_index('ix_audit_log_user_id_at', 'audit_log', ['user_id', 'at'], unique=False)
    op.create_table('email_pattern',
    sa.Column('domain', sa.Text(), nullable=False),
    sa.Column('pattern', sa.Text(), nullable=False),
    sa.Column('weight', sa.REAL(), server_default=sa.text('0'), nullable=False),
    sa.Column('observed_bounces', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.PrimaryKeyConstraint('domain', 'pattern', name=op.f('pk_email_pattern'))
    )
    op.create_table('entity',
    sa.Column('entity_id', sa.UUID(as_uuid=False), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('kind', sa.Text(), nullable=False),
    sa.Column('canonical_name', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("kind IN ('company','person')", name=op.f('ck_entity_kind')),
    sa.PrimaryKeyConstraint('entity_id', name=op.f('pk_entity'))
    )
    op.create_index('ix_entity_canonical_name', 'entity', ['canonical_name'], unique=False)
    op.create_table('ingest_watermark',
    sa.Column('source_key', sa.Text(), nullable=False),
    sa.Column('cursor', sa.Text(), nullable=True),
    sa.Column('last_success_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('backoff_until', sa.DateTime(timezone=True), nullable=True),
    sa.Column('consecutive_failures', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.PrimaryKeyConstraint('source_key', name=op.f('pk_ingest_watermark'))
    )
    op.create_table('sector_node',
    sa.Column('path', margin.types.LTree(), nullable=False),
    sa.Column('label', sa.Text(), nullable=False),
    sa.Column('depth', sa.SmallInteger(), nullable=False),
    sa.CheckConstraint('depth >= 1 AND depth <= 3 AND depth = nlevel(path)', name=op.f('ck_sector_node_depth_matches')),
    sa.PrimaryKeyConstraint('path', name=op.f('pk_sector_node'))
    )
    op.create_table('source',
    sa.Column('source_id', sa.UUID(as_uuid=False), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('kind', sa.Text(), nullable=False),
    sa.Column('url', sa.Text(), nullable=False),
    sa.Column('fetched_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('robots_ok', sa.Boolean(), nullable=False),
    sa.Column('evidence_hash', sa.String(length=64), nullable=False),
    sa.PrimaryKeyConstraint('source_id', name=op.f('pk_source'))
    )
    op.create_index('ix_source_url_fetched_at', 'source', ['url', 'fetched_at'], unique=False)
    op.create_table('suppression',
    sa.Column('suppression_id', sa.UUID(as_uuid=False), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('address_sha256', sa.String(length=64), nullable=True),
    sa.Column('domain', sa.Text(), nullable=True),
    sa.Column('reason', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("reason IN ('unsubscribe','bounce','complaint','erasure','manual')", name=op.f('ck_suppression_reason')),
    sa.CheckConstraint('num_nonnulls(address_sha256, domain) = 1', name=op.f('ck_suppression_address_xor_domain')),
    sa.PrimaryKeyConstraint('suppression_id', name=op.f('pk_suppression'))
    )
    op.create_index('ix_suppression_address_sha256', 'suppression', ['address_sha256'], unique=True, postgresql_where=sa.text('address_sha256 IS NOT NULL'))
    op.create_index('ix_suppression_domain', 'suppression', ['domain'], unique=True, postgresql_where=sa.text('domain IS NOT NULL'))
    op.create_table('survivorship_rule',
    sa.Column('predicate', sa.Text(), nullable=False),
    sa.Column('strategy', sa.Text(), nullable=False),
    sa.Column('tier_order', postgresql.ARRAY(sa.Text()), nullable=True),
    sa.CheckConstraint("strategy <> 'highest_tier' OR tier_order IS NOT NULL", name=op.f('ck_survivorship_rule_tier_order_required')),
    sa.CheckConstraint("strategy IN ('most_recent','highest_tier','most_specific','manual')", name=op.f('ck_survivorship_rule_strategy')),
    sa.PrimaryKeyConstraint('predicate', name=op.f('pk_survivorship_rule'))
    )
    op.create_table('company',
    sa.Column('company_id', sa.UUID(as_uuid=False), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('entity_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('domain', sa.Text(), nullable=True),
    sa.Column('cin', sa.String(length=21), nullable=True),
    sa.Column('sector', margin.types.LTree(), nullable=True),
    sa.Column('hq_city', sa.Text(), nullable=True),
    sa.Column('hq_timezone', sa.Text(), server_default=sa.text("'Asia/Kolkata'"), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('tech_csv', sa.Text(), nullable=True),
    sa.Column('recent_text', sa.Text(), nullable=True),
    sa.Column('search', postgresql.TSVECTOR(), nullable=True),
    sa.Column('embedding', pgvector.sqlalchemy.HALFVEC(dim=384), nullable=True),
    sa.CheckConstraint('sector IS NULL OR nlevel(sector) <= 3', name=op.f('ck_company_sector_depth')),
    sa.ForeignKeyConstraint(['entity_id'], ['entity.entity_id'], name=op.f('fk_company_entity_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('company_id', name=op.f('pk_company')),
    sa.UniqueConstraint('entity_id', name='uq_company_entity_id')
    )
    op.create_index('ix_company_cin', 'company', ['cin'], unique=True, postgresql_where=sa.text('cin IS NOT NULL'))
    op.create_index('ix_company_domain', 'company', ['domain'], unique=False, postgresql_where=sa.text('domain IS NOT NULL'))
    op.create_index('ix_company_embedding', 'company', ['embedding'], unique=False, postgresql_using='hnsw', postgresql_with={'m': 16, 'ef_construction': 64}, postgresql_ops={'embedding': 'halfvec_cosine_ops'})
    op.create_index('ix_company_search', 'company', ['search'], unique=False, postgresql_using='gin')
    op.create_index('ix_company_sector', 'company', ['sector'], unique=False, postgresql_using='gist')
    op.create_table('entity_block',
    sa.Column('block_key', sa.Text(), nullable=False),
    sa.Column('entity_id', sa.UUID(as_uuid=False), nullable=False),
    sa.ForeignKeyConstraint(['entity_id'], ['entity.entity_id'], name=op.f('fk_entity_block_entity_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('block_key', 'entity_id', name=op.f('pk_entity_block'))
    )
    op.create_table('entity_merge',
    sa.Column('surviving_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('absorbed_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('decided_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('reversible', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.CheckConstraint('surviving_id <> absorbed_id', name=op.f('ck_entity_merge_not_self')),
    sa.ForeignKeyConstraint(['absorbed_id'], ['entity.entity_id'], name=op.f('fk_entity_merge_absorbed_id')),
    sa.ForeignKeyConstraint(['surviving_id'], ['entity.entity_id'], name=op.f('fk_entity_merge_surviving_id')),
    sa.PrimaryKeyConstraint('surviving_id', 'absorbed_id', name=op.f('pk_entity_merge'))
    )
    op.create_table('er_decision',
    sa.Column('pair_id', sa.Text(), nullable=False),
    sa.Column('left_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('right_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('score', sa.REAL(), nullable=False),
    sa.Column('signals', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('decision', sa.Text(), nullable=False),
    sa.Column('decided_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("decision IN ('merge','distinct','review')", name=op.f('ck_er_decision_decision')),
    sa.CheckConstraint('score >= 0 AND score <= 1', name=op.f('ck_er_decision_score_range')),
    sa.ForeignKeyConstraint(['left_id'], ['entity.entity_id'], name=op.f('fk_er_decision_left_id')),
    sa.ForeignKeyConstraint(['right_id'], ['entity.entity_id'], name=op.f('fk_er_decision_right_id')),
    sa.PrimaryKeyConstraint('pair_id', name=op.f('pk_er_decision'))
    )
    op.create_index('ix_er_decision_decision', 'er_decision', ['decision'], unique=False, postgresql_where=sa.text("decision = 'review'"))
    op.create_table('fact',
    sa.Column('fact_id', sa.String(length=64), nullable=False),
    sa.Column('subject_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('predicate', sa.Text(), nullable=False),
    sa.Column('object_json', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('valid_from', sa.Date(), nullable=False),
    sa.Column('valid_to', sa.Date(), nullable=True),
    sa.Column('asserted_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('retracted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('source_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('extractor', sa.Text(), nullable=False),
    sa.Column('confidence', sa.REAL(), nullable=False),
    sa.Column('evidence_span', sa.Text(), nullable=False),
    sa.Column('evidence_hash', sa.String(length=64), nullable=False),
    sa.CheckConstraint('confidence >= 0 AND confidence <= 1', name=op.f('ck_fact_confidence_range')),
    sa.CheckConstraint('valid_to IS NULL OR valid_to >= valid_from', name=op.f('ck_fact_valid_range')),
    sa.ForeignKeyConstraint(['source_id'], ['source.source_id'], name=op.f('fk_fact_source_id')),
    sa.ForeignKeyConstraint(['subject_id'], ['entity.entity_id'], name=op.f('fk_fact_subject_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('fact_id', name=op.f('pk_fact'))
    )
    op.create_index('ix_fact_asof', 'fact', ['subject_id', 'valid_from', 'valid_to'], unique=False, postgresql_where=sa.text('retracted_at IS NULL'))
    op.create_index('ix_fact_live', 'fact', ['subject_id', 'predicate'], unique=False, postgresql_where=sa.text('retracted_at IS NULL AND valid_to IS NULL'))
    op.create_table('mailbox',
    sa.Column('mailbox_id', sa.UUID(as_uuid=False), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('user_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('provider', sa.Text(), nullable=False),
    sa.Column('address', sa.Text(), nullable=False),
    sa.Column('display_name', sa.Text(), nullable=True),
    sa.Column('refresh_token', sa.LargeBinary(), nullable=True),
    sa.Column('token_nonce', sa.LargeBinary(), nullable=True),
    sa.Column('scopes', postgresql.ARRAY(sa.Text()), server_default=sa.text("'{}'::text[]"), nullable=False),
    sa.Column('status', sa.Text(), server_default=sa.text("'connected'"), nullable=False),
    sa.Column('daily_cap', sa.SmallInteger(), server_default=sa.text('5'), nullable=False),
    sa.Column('warmup_day', sa.SmallInteger(), server_default=sa.text('1'), nullable=False),
    sa.Column('history_id', sa.BigInteger(), nullable=True),
    sa.Column('last_polled_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("provider IN ('gmail','smtp')", name=op.f('ck_mailbox_provider')),
    sa.CheckConstraint("status IN ('connected','revoked','error')", name=op.f('ck_mailbox_status')),
    sa.CheckConstraint('(refresh_token IS NULL) = (token_nonce IS NULL)', name=op.f('ck_mailbox_token_nonce_paired')),
    sa.ForeignKeyConstraint(['user_id'], ['app_user.user_id'], name=op.f('fk_mailbox_user_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('mailbox_id', name=op.f('pk_mailbox')),
    sa.UniqueConstraint('user_id', 'provider', 'address', name='uq_mailbox_user_id')
    )
    op.create_table('person',
    sa.Column('person_id', sa.UUID(as_uuid=False), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('entity_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('public_role', sa.Text(), nullable=True),
    sa.ForeignKeyConstraint(['entity_id'], ['entity.entity_id'], name=op.f('fk_person_entity_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('person_id', name=op.f('pk_person')),
    sa.UniqueConstraint('entity_id', name='uq_person_entity_id')
    )
    op.create_table('product_event',
    sa.Column('event_id', sa.UUID(as_uuid=False), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('user_id', sa.UUID(as_uuid=False), nullable=True),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['app_user.user_id'], name=op.f('fk_product_event_user_id'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('event_id', name=op.f('pk_product_event'))
    )
    op.create_index('ix_product_event_name_at', 'product_event', ['name', 'at'], unique=False)
    op.create_table('profile',
    sa.Column('profile_id', sa.UUID(as_uuid=False), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('user_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.Column('resume_ref', sa.Text(), nullable=True),
    sa.Column('facts', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('preferences', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('voice', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('constraints', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('version >= 1', name=op.f('ck_profile_version_positive')),
    sa.ForeignKeyConstraint(['user_id'], ['app_user.user_id'], name=op.f('fk_profile_user_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('profile_id', name=op.f('pk_profile')),
    sa.UniqueConstraint('user_id', 'version', name='uq_profile_user_id')
    )
    op.create_table('quota_ledger',
    sa.Column('resource', sa.Text(), nullable=False),
    sa.Column('user_scope', sa.UUID(as_uuid=False), server_default=sa.text("'00000000-0000-0000-0000-000000000000'"), nullable=False),
    sa.Column('user_id', sa.UUID(as_uuid=False), nullable=True),
    sa.Column('window_start', sa.DateTime(timezone=True), nullable=False),
    sa.Column('used', sa.BigInteger(), server_default=sa.text('0'), nullable=False),
    sa.Column('limit_val', sa.BigInteger(), nullable=False),
    sa.CheckConstraint("user_scope = coalesce(user_id, '00000000-0000-0000-0000-000000000000'::uuid)", name=op.f('ck_quota_ledger_user_scope_matches')),
    sa.CheckConstraint('used >= 0 AND limit_val >= 0', name=op.f('ck_quota_ledger_non_negative')),
    sa.ForeignKeyConstraint(['user_id'], ['app_user.user_id'], name=op.f('fk_quota_ledger_user_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('resource', 'user_scope', 'window_start', name=op.f('pk_quota_ledger'))
    )
    op.create_table('raw_document',
    sa.Column('doc_id', sa.UUID(as_uuid=False), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('source_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('body', sa.Text(), nullable=False),
    sa.Column('fetched_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['source_id'], ['source.source_id'], name=op.f('fk_raw_document_source_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('doc_id', name=op.f('pk_raw_document'))
    )
    op.create_index('ix_raw_document_fetched_at', 'raw_document', ['fetched_at'], unique=False)
    op.create_table('template',
    sa.Column('template_id', sa.UUID(as_uuid=False), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('user_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('kind', sa.Text(), nullable=False),
    sa.Column('body', sa.Text(), nullable=False),
    sa.Column('is_default', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['app_user.user_id'], name=op.f('fk_template_user_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('template_id', name=op.f('pk_template'))
    )
    op.create_index('ix_template_user_id_kind', 'template', ['user_id', 'kind'], unique=True, postgresql_where=sa.text('is_default'))
    op.create_table('user_setting',
    sa.Column('user_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('send_days', postgresql.ARRAY(sa.SmallInteger()), server_default=sa.text("'{1,2,3,4,5}'::smallint[]"), nullable=False),
    sa.Column('send_window', sa.Text(), server_default=sa.text("'09:00-17:00'"), nullable=False),
    sa.Column('daily_target', sa.SmallInteger(), server_default=sa.text('10'), nullable=False),
    sa.Column('signature', sa.Text(), nullable=True),
    sa.Column('never_mention', postgresql.ARRAY(sa.Text()), server_default=sa.text("'{}'::text[]"), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('daily_target >= 0 AND daily_target <= 100', name=op.f('ck_user_setting_daily_target_range')),
    sa.ForeignKeyConstraint(['user_id'], ['app_user.user_id'], name=op.f('fk_user_setting_user_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', name=op.f('pk_user_setting'))
    )
    op.create_table('work_item',
    sa.Column('work_id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('kind', sa.Text(), nullable=False),
    sa.Column('subject_id', sa.UUID(as_uuid=False), nullable=True),
    sa.Column('user_id', sa.UUID(as_uuid=False), nullable=True),
    sa.Column('priority', sa.SmallInteger(), server_default=sa.text('5'), nullable=False),
    sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('state', sa.Text(), server_default=sa.text("'ready'"), nullable=False),
    sa.Column('lease_until', sa.DateTime(timezone=True), nullable=True),
    sa.Column('attempts', sa.SmallInteger(), server_default=sa.text('0'), nullable=False),
    sa.Column('not_before', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('dedupe_key', sa.Text(), nullable=True),
    sa.Column('last_error', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("(state = 'leased') = (lease_until IS NOT NULL)", name=op.f('ck_work_item_lease_matches_state')),
    sa.CheckConstraint("state IN ('ready','leased','done','failed')", name=op.f('ck_work_item_state')),
    sa.CheckConstraint('priority >= 1 AND priority <= 9', name=op.f('ck_work_item_priority_range')),
    sa.ForeignKeyConstraint(['user_id'], ['app_user.user_id'], name=op.f('fk_work_item_user_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('work_id', name=op.f('pk_work_item')),
    sa.UniqueConstraint('dedupe_key', name='uq_work_item_dedupe_key')
    )
    op.create_index('ix_work_item_kind', 'work_item', ['kind', 'priority', 'not_before'], unique=False, postgresql_where=sa.text("state = 'ready'"))
    op.create_index('ix_work_item_lease_until', 'work_item', ['lease_until'], unique=False, postgresql_where=sa.text("state = 'leased'"))
    op.create_table('affiliation',
    sa.Column('person_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('company_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('role', sa.Text(), nullable=False),
    sa.Column('valid_from', sa.Date(), nullable=False),
    sa.Column('valid_to', sa.Date(), nullable=True),
    sa.CheckConstraint('valid_to IS NULL OR valid_to >= valid_from', name=op.f('ck_affiliation_valid_range')),
    sa.ForeignKeyConstraint(['company_id'], ['company.company_id'], name=op.f('fk_affiliation_company_id'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['person_id'], ['person.person_id'], name=op.f('fk_affiliation_person_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('person_id', 'company_id', 'role', name=op.f('pk_affiliation'))
    )
    op.create_index('ix_affiliation_current', 'affiliation', ['company_id'], unique=False, postgresql_where=sa.text('valid_to IS NULL'))
    op.create_table('candidate_score',
    sa.Column('user_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('person_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('profile_version', sa.Integer(), nullable=False),
    sa.Column('fit', sa.REAL(), nullable=False),
    sa.Column('warrant', sa.REAL(), nullable=False),
    sa.Column('receptivity', sa.REAL(), nullable=False),
    sa.Column('computed_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('fit >= 0 AND fit <= 1 AND warrant >= 0 AND warrant <= 1 AND receptivity >= 0 AND receptivity <= 1', name=op.f('ck_candidate_score_axes_range')),
    sa.ForeignKeyConstraint(['person_id'], ['person.person_id'], name=op.f('fk_candidate_score_person_id'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['app_user.user_id'], name=op.f('fk_candidate_score_user_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', 'person_id', 'profile_version', name=op.f('pk_candidate_score'))
    )
    op.create_table('draft',
    sa.Column('draft_id', sa.UUID(as_uuid=False), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('user_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('person_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('profile_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('state', sa.Text(), server_default=sa.text("'generating'"), nullable=False),
    sa.Column('model', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("state IN ('generating','gating','review','approved','held','rejected','sent')", name=op.f('ck_draft_state')),
    sa.ForeignKeyConstraint(['person_id'], ['person.person_id'], name=op.f('fk_draft_person_id'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['profile_id'], ['profile.profile_id'], name=op.f('fk_draft_profile_id')),
    sa.ForeignKeyConstraint(['user_id'], ['app_user.user_id'], name=op.f('fk_draft_user_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('draft_id', name=op.f('pk_draft'))
    )
    op.create_index('ix_draft_user_id_state', 'draft', ['user_id', 'state'], unique=False)
    op.create_table('email_candidate',
    sa.Column('id', sa.UUID(as_uuid=False), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('person_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('address', sa.Text(), nullable=False),
    sa.Column('address_sha256', sa.String(length=64), nullable=False),
    sa.Column('pattern', sa.Text(), nullable=True),
    sa.Column('status', sa.Text(), nullable=False),
    sa.Column('confidence', sa.REAL(), nullable=False),
    sa.Column('mx_ok', sa.Boolean(), nullable=True),
    sa.Column('domain_catch_all', sa.Boolean(), nullable=True),
    sa.Column('found_via', sa.Text(), nullable=False),
    sa.Column('evidence_url', sa.Text(), nullable=True),
    sa.Column('last_checked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('bounced_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("status <> 'confirmed' OR evidence_url IS NOT NULL", name=op.f('ck_email_candidate_confirmed_needs_evidence')),
    sa.CheckConstraint("status IN ('confirmed','inferred','guessed','unverifiable','suppressed','bounced')", name=op.f('ck_email_candidate_status')),
    sa.CheckConstraint('confidence >= 0 AND confidence <= 1', name=op.f('ck_email_candidate_confidence_range')),
    sa.ForeignKeyConstraint(['person_id'], ['person.person_id'], name=op.f('fk_email_candidate_person_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_email_candidate')),
    sa.UniqueConstraint('person_id', 'address_sha256', name='uq_email_candidate_person_id')
    )
    op.create_index('ix_email_candidate_status', 'email_candidate', ['status'], unique=False)
    op.create_table('thread',
    sa.Column('thread_id', sa.UUID(as_uuid=False), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('user_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('person_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('provider_thread_id', sa.Text(), nullable=True),
    sa.Column('state', sa.Text(), server_default=sa.text("'open'"), nullable=False),
    sa.Column('last_event_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("state IN ('open','replied','closed','bounced')", name=op.f('ck_thread_state')),
    sa.ForeignKeyConstraint(['person_id'], ['person.person_id'], name=op.f('fk_thread_person_id'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['app_user.user_id'], name=op.f('fk_thread_user_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('thread_id', name=op.f('pk_thread'))
    )
    op.create_index('ix_thread_user_id_state', 'thread', ['user_id', 'state'], unique=False)
    op.create_table('draft_sentence',
    sa.Column('draft_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('ordinal', sa.SmallInteger(), nullable=False),
    sa.Column('text', sa.Text(), nullable=False),
    sa.ForeignKeyConstraint(['draft_id'], ['draft.draft_id'], name=op.f('fk_draft_sentence_draft_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('draft_id', 'ordinal', name=op.f('pk_draft_sentence'))
    )
    op.create_table('gate_result',
    sa.Column('draft_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('gate', sa.Text(), nullable=False),
    sa.Column('outcome', sa.Text(), nullable=False),
    sa.Column('score', sa.REAL(), nullable=True),
    sa.Column('threshold', sa.REAL(), nullable=True),
    sa.Column('duration_ms', sa.Integer(), nullable=False),
    sa.CheckConstraint("outcome IN ('pass','reject','abstain')", name=op.f('ck_gate_result_outcome')),
    sa.ForeignKeyConstraint(['draft_id'], ['draft.draft_id'], name=op.f('fk_gate_result_draft_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('draft_id', 'gate', name=op.f('pk_gate_result'))
    )
    op.create_table('message',
    sa.Column('message_id', sa.UUID(as_uuid=False), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('thread_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('direction', sa.Text(), nullable=False),
    sa.Column('rfc_message_id', sa.Text(), nullable=True),
    sa.Column('in_reply_to', sa.Text(), nullable=True),
    sa.Column('body_text', sa.Text(), nullable=True),
    sa.Column('classification', sa.Text(), nullable=True),
    sa.Column('received_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("classification IS NULL OR classification IN ('positive','referral','decline','later','auto_reply','bounce','unclear')", name=op.f('ck_message_classification')),
    sa.CheckConstraint("direction IN ('outbound','inbound')", name=op.f('ck_message_direction')),
    sa.ForeignKeyConstraint(['thread_id'], ['thread.thread_id'], name=op.f('fk_message_thread_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('message_id', name=op.f('pk_message'))
    )
    op.create_index('ix_message_rfc_message_id', 'message', ['rfc_message_id'], unique=False, postgresql_where=sa.text('rfc_message_id IS NOT NULL'))
    op.create_table('outbox',
    sa.Column('outbox_id', sa.UUID(as_uuid=False), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('user_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('mailbox_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('idempotency_key', sa.Text(), nullable=False),
    sa.Column('draft_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('recipient', sa.Text(), nullable=False),
    sa.Column('state', sa.Text(), server_default=sa.text("'queued'"), nullable=False),
    sa.Column('lease_until', sa.DateTime(timezone=True), nullable=True),
    sa.Column('attempts', sa.SmallInteger(), server_default=sa.text('0'), nullable=False),
    sa.Column('provider_msg_id', sa.Text(), nullable=True),
    sa.Column('rfc_message_id', sa.Text(), nullable=True),
    sa.Column('thread_id', sa.UUID(as_uuid=False), nullable=True),
    sa.Column('unsubscribe_token', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("state IN ('queued','leased','sent','bounced','suppressed','uncertain','failed')", name=op.f('ck_outbox_state')),
    sa.ForeignKeyConstraint(['draft_id'], ['draft.draft_id'], name=op.f('fk_outbox_draft_id')),
    sa.ForeignKeyConstraint(['mailbox_id'], ['mailbox.mailbox_id'], name=op.f('fk_outbox_mailbox_id')),
    sa.ForeignKeyConstraint(['thread_id'], ['thread.thread_id'], name=op.f('fk_outbox_thread_id'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['user_id'], ['app_user.user_id'], name=op.f('fk_outbox_user_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('outbox_id', name=op.f('pk_outbox')),
    sa.UniqueConstraint('idempotency_key', name='uq_outbox_idempotency_key'),
    sa.UniqueConstraint('unsubscribe_token', name='uq_outbox_unsubscribe_token')
    )
    op.create_index('ix_outbox_created_at', 'outbox', ['created_at'], unique=False, postgresql_where=sa.text("state = 'uncertain'"))
    op.create_index('ix_outbox_state', 'outbox', ['state', 'created_at'], unique=False)
    op.create_table('outreach_event',
    sa.Column('event_id', sa.UUID(as_uuid=False), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('user_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('draft_id', sa.UUID(as_uuid=False), nullable=True),
    sa.Column('person_id', sa.UUID(as_uuid=False), nullable=True),
    sa.Column('type', sa.Text(), nullable=False),
    sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('occurred_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['draft_id'], ['draft.draft_id'], name=op.f('fk_outreach_event_draft_id')),
    sa.ForeignKeyConstraint(['person_id'], ['person.person_id'], name=op.f('fk_outreach_event_person_id')),
    sa.ForeignKeyConstraint(['user_id'], ['app_user.user_id'], name=op.f('fk_outreach_event_user_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('event_id', name=op.f('pk_outreach_event'))
    )
    op.create_index('ix_outreach_event_user_id_occurred_at', 'outreach_event', ['user_id', 'occurred_at'], unique=False)
    op.create_table('draft_binding',
    sa.Column('draft_id', sa.UUID(as_uuid=False), nullable=False),
    sa.Column('ordinal', sa.SmallInteger(), nullable=False),
    sa.Column('fact_id', sa.String(length=64), nullable=False),
    sa.Column('span_start', sa.Integer(), nullable=False),
    sa.Column('span_end', sa.Integer(), nullable=False),
    sa.CheckConstraint('span_end > span_start AND span_start >= 0', name=op.f('ck_draft_binding_span_order')),
    sa.ForeignKeyConstraint(['draft_id', 'ordinal'], ['draft_sentence.draft_id', 'draft_sentence.ordinal'], name='fk_draft_binding_sentence', ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['fact_id'], ['fact.fact_id'], name=op.f('fk_draft_binding_fact_id')),
    sa.PrimaryKeyConstraint('draft_id', 'ordinal', 'fact_id', name=op.f('pk_draft_binding'))
    )


    # ── audit_log is append-only (Appendix B note 4, §9.10) ─────────────
    #
    # A grant would be enough for the application role and useless against the
    # owner, and the owner is who runs migrations and ad-hoc repairs. So the
    # control is a trigger: it holds whoever is connected, superuser included.
    #
    # DELETE is refused outright. UPDATE is refused except for the one change
    # §11.11 requires — reducing a deleted user's rows to a hashed subject —
    # because an audit row that can be rewritten is not evidence.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION audit_log_is_append_only()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION
              'audit_log is append-only: DELETE is refused (BLUEPRINT.md 9.10)';
          END IF;
          IF ROW(NEW.audit_id, NEW.actor, NEW.action, NEW.trace_id, NEW.at)
             IS DISTINCT FROM
             ROW(OLD.audit_id, OLD.actor, OLD.action, OLD.trace_id, OLD.at) THEN
            RAISE EXCEPTION
              'audit_log is append-only: only user_id and subject may be '
              'pseudonymised (BLUEPRINT.md 11.11)';
          END IF;
          RETURN NEW;
        END $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER audit_log_append_only
        BEFORE UPDATE OR DELETE ON audit_log
        FOR EACH ROW EXECUTE FUNCTION audit_log_is_append_only()
        """
    )
    # Belt as well as braces: the application role never needs either verb.
    op.execute("REVOKE DELETE, TRUNCATE ON audit_log FROM PUBLIC")

    # ── the sector taxonomy, seeded (ADR-0001) ──────────────────────────
    #
    # The tree is code (margin/taxonomy.py) and this is its state at revision
    # 0001. A later change to the tree is a new migration plus a rescore,
    # because candidate_score is a function of sector.
    op.bulk_insert(
        sa.table(
            "sector_node",
            sa.column("path", margin.types.LTree()),
            sa.column("label", sa.Text()),
            sa.column("depth", sa.SmallInteger()),
        ),
        [
            {"path": path, "label": path.rsplit(".", 1)[-1], "depth": path.count(".") + 1}
            for path in SECTOR_PATHS
        ],
    )

    # company.sector must be a path the taxonomy actually contains. A FK is the
    # cheapest place to catch an extractor inventing `fintech.lending.msme`.
    op.create_foreign_key(
        "fk_company_sector",
        "company",
        "sector_node",
        ["sector"],
        ["path"],
        onupdate="CASCADE",
    )


def downgrade() -> None:
    raise RuntimeError(
        "Migrations are forward-only (BLUEPRINT.md §11.13). "
        "Restore from a backup (§9.9) and roll forward."
    )
