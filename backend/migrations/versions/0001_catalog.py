"""Catalog identities, offers, and evidence."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('categories',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('name', sa.String(length=80), nullable=False),
    sa.Column('normalized_name', sa.Text(), nullable=False),
    sa.Column('author_id', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('normalized_name')
    )
    op.create_table('companies',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('name', sa.String(length=160), nullable=False),
    sa.Column('legal_name', sa.Text(), nullable=True),
    sa.Column('publication_status', sa.String(length=16), server_default='draft', nullable=False),
    sa.Column('verification_status', sa.String(length=16), server_default='unverified', nullable=False),
    sa.Column('origin', sa.String(length=16), server_default='source', nullable=False),
    sa.Column('merged_into_id', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("(publication_status = 'merged') = (merged_into_id IS NOT NULL) AND merged_into_id <> id", name='company_merge_target'),
    sa.CheckConstraint("origin IN ('source', 'manual')", name='company_origin'),
    sa.CheckConstraint("publication_status IN ('draft', 'published', 'merged')", name='company_publication_status'),
    sa.CheckConstraint("verification_status IN ('unverified', 'verified')", name='company_verification_status'),
    sa.ForeignKeyConstraint(['merged_into_id'], ['companies.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_companies_merged_into_id'), 'companies', ['merged_into_id'], unique=False)
    op.create_table('sources',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('code', sa.String(length=80), nullable=False),
    sa.Column('adapter', sa.String(length=80), nullable=False),
    sa.Column('kind', sa.String(length=40), nullable=False),
    sa.Column('allowed_hosts', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('crawl_mode', sa.String(length=40), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('code')
    )
    op.create_table('territories',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('code', sa.String(length=80), nullable=False),
    sa.Column('name', sa.String(length=160), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('parent_id', sa.Uuid(), nullable=True),
    sa.CheckConstraint("kind IN ('country', 'region', 'city')", name='territory_kind'),
    sa.CheckConstraint('parent_id <> id', name='territory_not_own_parent'),
    sa.ForeignKeyConstraint(['parent_id'], ['territories.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('code')
    )
    op.create_index(op.f('ix_territories_parent_id'), 'territories', ['parent_id'], unique=False)
    op.create_table('company_identifiers',
    sa.Column('kind', sa.String(length=40), nullable=False),
    sa.Column('value', sa.String(length=160), nullable=False),
    sa.Column('company_id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['company_id'], ['companies.id'], ),
    sa.PrimaryKeyConstraint('kind', 'value')
    )
    op.create_index(op.f('ix_company_identifiers_company_id'), 'company_identifiers', ['company_id'], unique=False)
    op.create_table('supplier_products',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('company_id', sa.Uuid(), nullable=False),
    sa.Column('name', sa.Text(), nullable=True),
    sa.ForeignKeyConstraint(['company_id'], ['companies.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_supplier_products_company_id'), 'supplier_products', ['company_id'], unique=False)
    op.create_table('offers',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('supplier_product_id', sa.Uuid(), nullable=False),
    sa.Column('category_id', sa.Uuid(), nullable=False),
    sa.Column('warehouse', sa.Text(), nullable=True),
    sa.Column('variant', sa.Text(), nullable=True),
    sa.Column('channel', sa.Text(), nullable=True),
    sa.ForeignKeyConstraint(['category_id'], ['categories.id'], ),
    sa.ForeignKeyConstraint(['supplier_product_id'], ['supplier_products.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_offers_category_id'), 'offers', ['category_id'], unique=False)
    op.create_index(op.f('ix_offers_supplier_product_id'), 'offers', ['supplier_product_id'], unique=False)
    op.create_table('delivery_rules',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('offer_id', sa.Uuid(), nullable=False),
    sa.Column('territory_id', sa.Uuid(), nullable=True),
    sa.Column('parent_rule_id', sa.Uuid(), nullable=True),
    sa.Column('method', sa.String(length=24), nullable=False),
    sa.Column('is_excluded', sa.Boolean(), server_default=sa.false(), nullable=False),
    sa.Column('address_exceptions', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('dispatch_location', sa.Text(), nullable=True),
    sa.CheckConstraint("method IN ('supplier_delivery', 'carrier', 'pickup')", name='delivery_rule_method'),
    sa.CheckConstraint('parent_rule_id IS NULL OR (is_excluded AND parent_rule_id <> id)', name='delivery_rule_parent_is_scope'),
    sa.ForeignKeyConstraint(['offer_id'], ['offers.id'], ),
    sa.ForeignKeyConstraint(['parent_rule_id', 'offer_id'], ['delivery_rules.id', 'delivery_rules.offer_id'], name='fk_delivery_rules_parent_offer'),
    sa.ForeignKeyConstraint(['territory_id'], ['territories.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('id', 'offer_id', name='uq_delivery_rules_offer_identity')
    )
    op.create_index(op.f('ix_delivery_rules_offer_id'), 'delivery_rules', ['offer_id'], unique=False)
    op.create_index(op.f('ix_delivery_rules_parent_rule_id'), 'delivery_rules', ['parent_rule_id'], unique=False)
    op.create_index(op.f('ix_delivery_rules_territory_id'), 'delivery_rules', ['territory_id'], unique=False)
    op.create_table('manual_candidates',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('offer_id', sa.Uuid(), nullable=False),
    sa.Column('author_id', sa.Uuid(), nullable=True),
    sa.Column('request_key', sa.String(length=160), nullable=False),
    sa.Column('submitted_url', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['offer_id'], ['offers.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('author_id', 'request_key', name='uq_manual_candidates_request')
    )
    op.create_index(op.f('ix_manual_candidates_offer_id'), 'manual_candidates', ['offer_id'], unique=False)
    op.create_table('source_bindings',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('source_id', sa.Uuid(), nullable=False),
    sa.Column('company_id', sa.Uuid(), nullable=True),
    sa.Column('offer_id', sa.Uuid(), nullable=True),
    sa.Column('current_url', sa.Text(), nullable=False),
    sa.Column('previous_urls', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('last_attempt_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_success_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_attempt_result', sa.String(length=40), nullable=True),
    sa.CheckConstraint('(company_id IS NOT NULL) <> (offer_id IS NOT NULL)', name='binding_one_subject'),
    sa.ForeignKeyConstraint(['company_id'], ['companies.id'], ),
    sa.ForeignKeyConstraint(['offer_id'], ['offers.id'], ),
    sa.ForeignKeyConstraint(['source_id'], ['sources.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('id', 'source_id', name='uq_source_bindings_source_identity')
    )
    op.create_index(op.f('ix_source_bindings_company_id'), 'source_bindings', ['company_id'], unique=False)
    op.create_index(op.f('ix_source_bindings_offer_id'), 'source_bindings', ['offer_id'], unique=False)
    op.create_index(op.f('ix_source_bindings_source_id'), 'source_bindings', ['source_id'], unique=False)
    op.create_table('contacts',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('company_id', sa.Uuid(), nullable=False),
    sa.Column('kind', sa.String(length=24), nullable=False),
    sa.Column('value', sa.Text(), nullable=False),
    sa.Column('label', sa.Text(), nullable=True),
    sa.Column('source_binding_id', sa.Uuid(), nullable=True),
    sa.Column('source_url', sa.Text(), nullable=True),
    sa.Column('observed_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['company_id'], ['companies.id'], ),
    sa.ForeignKeyConstraint(['source_binding_id'], ['source_bindings.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_contacts_company_id'), 'contacts', ['company_id'], unique=False)
    op.create_index(op.f('ix_contacts_source_binding_id'), 'contacts', ['source_binding_id'], unique=False)
    op.create_table('facts',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('company_id', sa.Uuid(), nullable=True),
    sa.Column('offer_id', sa.Uuid(), nullable=True),
    sa.Column('delivery_rule_id', sa.Uuid(), nullable=True),
    sa.Column('kind', sa.String(length=64), nullable=False),
    sa.Column('scope_key', sa.String(length=160), server_default='', nullable=False),
    sa.Column('value', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('original_text', sa.Text(), nullable=True),
    sa.Column('origin', sa.String(length=16), server_default='source', nullable=False),
    sa.Column('status', sa.String(length=16), server_default='current', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('last_confirmed_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("\n            kind <> 'price' OR COALESCE(\n                CASE value->>'kind'\n                    WHEN 'unknown' THEN true\n                    WHEN 'on_request' THEN true\n                    ELSE value->>'kind' IN ('fixed', 'estimate', 'from', 'range')\n                         AND value->>'amount' ~ '^[0-9]+([.][0-9]+)?$'\n                         AND value->>'currency' ~ '^[A-Z]{3}$'\n                         AND value->>'unit' <> ''\n                         AND (value->>'kind' <> 'range' OR value->>'amount_to' ~ '^[0-9]+([.][0-9]+)?$')\n                END, false\n            )\n            ", name='fact_price_value'),
    sa.CheckConstraint("jsonb_typeof(value) <> 'null'", name='fact_value_present'),
    sa.CheckConstraint("kind <> 'wholesale' OR jsonb_typeof(value) = 'boolean'", name='fact_wholesale_value'),
    sa.CheckConstraint("origin IN ('source', 'manual')", name='fact_origin'),
    sa.CheckConstraint("status IN ('current', 'disputed', 'superseded', 'withdrawn')", name='fact_status'),
    sa.CheckConstraint('(company_id IS NOT NULL) <> (offer_id IS NOT NULL)', name='fact_one_subject'),
    sa.CheckConstraint('delivery_rule_id IS NULL OR offer_id IS NOT NULL', name='fact_delivery_has_offer'),
    sa.ForeignKeyConstraint(['company_id'], ['companies.id'], ),
    sa.ForeignKeyConstraint(['delivery_rule_id', 'offer_id'], ['delivery_rules.id', 'delivery_rules.offer_id'], name='fk_facts_delivery_rule_offer'),
    sa.ForeignKeyConstraint(['offer_id'], ['offers.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_facts_company_id'), 'facts', ['company_id'], unique=False)
    op.create_index('ix_facts_delivery_rule_id', 'facts', ['delivery_rule_id'], unique=False)
    op.create_index(op.f('ix_facts_offer_id'), 'facts', ['offer_id'], unique=False)
    op.create_index('uq_facts_company_current', 'facts', ['company_id', 'kind', 'scope_key'], unique=True, postgresql_where=sa.text("company_id IS NOT NULL AND status IN ('current', 'disputed')"))
    op.create_index('uq_facts_offer_current', 'facts', ['offer_id', 'delivery_rule_id', 'kind', 'scope_key'], unique=True, postgresql_nulls_not_distinct=True, postgresql_where=sa.text("offer_id IS NOT NULL AND status IN ('current', 'disputed')"))
    op.create_table('source_binding_keys',
    sa.Column('source_id', sa.Uuid(), nullable=False),
    sa.Column('external_key', sa.String(length=1000), nullable=False),
    sa.Column('binding_id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['binding_id', 'source_id'], ['source_bindings.id', 'source_bindings.source_id'], name='fk_source_binding_keys_binding_source'),
    sa.PrimaryKeyConstraint('source_id', 'external_key')
    )
    op.create_index(op.f('ix_source_binding_keys_binding_id'), 'source_binding_keys', ['binding_id'], unique=False)
    op.create_table('fact_evidence',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('fact_id', sa.Uuid(), nullable=False),
    sa.Column('source_binding_id', sa.Uuid(), nullable=False),
    sa.Column('url', sa.Text(), nullable=False),
    sa.Column('excerpt', sa.Text(), nullable=False),
    sa.Column('observed_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('adapter_version', sa.String(length=80), nullable=False),
    sa.ForeignKeyConstraint(['fact_id'], ['facts.id'], ),
    sa.ForeignKeyConstraint(['source_binding_id'], ['source_bindings.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_fact_evidence_fact_id'), 'fact_evidence', ['fact_id'], unique=False)
    op.create_index(op.f('ix_fact_evidence_source_binding_id'), 'fact_evidence', ['source_binding_id'], unique=False)


def downgrade() -> None:
    op.drop_table('fact_evidence')
    op.drop_table('source_binding_keys')
    op.drop_table('facts')
    op.drop_table('contacts')
    op.drop_table('source_bindings')
    op.drop_table('manual_candidates')
    op.drop_table('delivery_rules')
    op.drop_table('offers')
    op.drop_table('supplier_products')
    op.drop_table('company_identifiers')
    op.drop_table('territories')
    op.drop_table('sources')
    op.drop_table('companies')
    op.drop_table('categories')
