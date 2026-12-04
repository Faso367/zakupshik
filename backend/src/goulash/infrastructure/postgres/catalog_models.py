"""Persistent catalog identities, offer conditions, and their provenance."""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from goulash.infrastructure.postgres.base import Base


class Category(Base):
    __tablename__ = "categories"

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(sa.String(80))
    normalized_name: Mapped[str] = mapped_column(sa.Text, unique=True)
    author_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=sa.func.now())


class Territory(Base):
    __tablename__ = "territories"
    __table_args__ = (
        sa.CheckConstraint("kind IN ('country', 'region', 'city')", name="territory_kind"),
        sa.CheckConstraint("parent_id <> id", name="territory_not_own_parent"),
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid4)
    code: Mapped[str] = mapped_column(sa.String(80), unique=True)
    name: Mapped[str] = mapped_column(sa.String(160))
    kind: Mapped[str] = mapped_column(sa.String(16))
    parent_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("territories.id"), index=True)

    parent: Mapped["Territory | None"] = relationship(remote_side=[id])


class Company(Base):
    __tablename__ = "companies"
    __table_args__ = (
        sa.CheckConstraint(
            "publication_status IN ('draft', 'published', 'merged')", name="company_publication_status",
        ),
        sa.CheckConstraint(
            "verification_status IN ('unverified', 'verified')", name="company_verification_status",
        ),
        sa.CheckConstraint("origin IN ('source', 'manual')", name="company_origin"),
        sa.CheckConstraint(
            "(publication_status = 'merged') = (merged_into_id IS NOT NULL) AND merged_into_id <> id",
            name="company_merge_target",
        ),
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(sa.String(160))
    legal_name: Mapped[str | None] = mapped_column(sa.Text)
    publication_status: Mapped[str] = mapped_column(sa.String(16), server_default="draft")
    verification_status: Mapped[str] = mapped_column(sa.String(16), server_default="unverified")
    origin: Mapped[str] = mapped_column(sa.String(16), server_default="source")
    merged_into_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("companies.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=sa.func.now())

    products: Mapped[list["SupplierProduct"]] = relationship(
        back_populates="company", order_by="SupplierProduct.id", passive_deletes="all",
    )
    contacts: Mapped[list["Contact"]] = relationship(
        back_populates="company", order_by="Contact.id", passive_deletes="all",
    )
    facts: Mapped[list["Fact"]] = relationship(
        back_populates="company", order_by="Fact.id", passive_deletes="all",
    )
    source_bindings: Mapped[list["SourceBinding"]] = relationship(
        back_populates="company", order_by="SourceBinding.id", passive_deletes="all",
    )


class CompanyIdentifier(Base):
    """An independently verified legal identity, such as a country-specific tax ID."""

    __tablename__ = "company_identifiers"

    kind: Mapped[str] = mapped_column(sa.String(40), primary_key=True)
    value: Mapped[str] = mapped_column(sa.String(160), primary_key=True)
    company_id: Mapped[UUID] = mapped_column(sa.ForeignKey("companies.id"), index=True)


class SupplierProduct(Base):
    __tablename__ = "supplier_products"

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid4)
    company_id: Mapped[UUID] = mapped_column(sa.ForeignKey("companies.id"), index=True)
    name: Mapped[str | None] = mapped_column(sa.Text)

    company: Mapped[Company] = relationship(back_populates="products")
    offers: Mapped[list["Offer"]] = relationship(
        back_populates="supplier_product", order_by="Offer.id", passive_deletes="all",
    )


class Offer(Base):
    __tablename__ = "offers"

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid4)
    supplier_product_id: Mapped[UUID] = mapped_column(sa.ForeignKey("supplier_products.id"), index=True)
    category_id: Mapped[UUID] = mapped_column(sa.ForeignKey("categories.id"), index=True)
    warehouse: Mapped[str | None] = mapped_column(sa.Text)
    variant: Mapped[str | None] = mapped_column(sa.Text)
    channel: Mapped[str | None] = mapped_column(sa.Text)

    supplier_product: Mapped[SupplierProduct] = relationship(back_populates="offers")
    category: Mapped[Category] = relationship()
    delivery_rules: Mapped[list["DeliveryRule"]] = relationship(
        back_populates="offer", order_by="DeliveryRule.id", passive_deletes="all",
    )
    facts: Mapped[list["Fact"]] = relationship(
        back_populates="offer", order_by="Fact.id", passive_deletes="all",
    )
    source_bindings: Mapped[list["SourceBinding"]] = relationship(
        back_populates="offer", order_by="SourceBinding.id", passive_deletes="all",
    )


class ManualCandidate(Base):
    """Each submission keeps its author and points into the ordinary offer graph."""

    __tablename__ = "manual_candidates"
    __table_args__ = (sa.UniqueConstraint("author_id", "request_key", name="uq_manual_candidates_request"),)

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid4)
    offer_id: Mapped[UUID] = mapped_column(sa.ForeignKey("offers.id"), index=True)
    author_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    request_key: Mapped[str] = mapped_column(sa.String(160))
    submitted_url: Mapped[str | None] = mapped_column(sa.Text)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=sa.func.now())


class DeliveryRule(Base):
    """A delivery scope. Its versioned conditions and provenance live in Fact."""

    __tablename__ = "delivery_rules"
    __table_args__ = (
        sa.UniqueConstraint("id", "offer_id", name="uq_delivery_rules_offer_identity"),
        sa.ForeignKeyConstraint(
            ["parent_rule_id", "offer_id"], ["delivery_rules.id", "delivery_rules.offer_id"],
            name="fk_delivery_rules_parent_offer",
        ),
        sa.CheckConstraint(
            "method IN ('supplier_delivery', 'carrier', 'pickup')", name="delivery_rule_method",
        ),
        sa.CheckConstraint(
            "parent_rule_id IS NULL OR (is_excluded AND parent_rule_id <> id)",
            name="delivery_rule_parent_is_scope",
        ),
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid4)
    offer_id: Mapped[UUID] = mapped_column(sa.ForeignKey("offers.id"), index=True)
    territory_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("territories.id"), index=True)
    parent_rule_id: Mapped[UUID | None] = mapped_column(sa.Uuid, index=True)
    method: Mapped[str] = mapped_column(sa.String(24))
    is_excluded: Mapped[bool] = mapped_column(sa.Boolean, server_default=sa.false())
    address_exceptions: Mapped[list[str]] = mapped_column(JSONB, server_default=sa.text("'[]'::jsonb"))
    dispatch_location: Mapped[str | None] = mapped_column(sa.Text)

    offer: Mapped[Offer] = relationship(back_populates="delivery_rules")
    territory: Mapped[Territory | None] = relationship()
    facts: Mapped[list["Fact"]] = relationship(viewonly=True, order_by="Fact.id")


class Source(Base):
    __tablename__ = "sources"

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid4)
    code: Mapped[str] = mapped_column(sa.String(80), unique=True)
    adapter: Mapped[str] = mapped_column(sa.String(80))
    kind: Mapped[str] = mapped_column(sa.String(40))
    allowed_hosts: Mapped[list[str]] = mapped_column(JSONB)
    crawl_mode: Mapped[str] = mapped_column(sa.String(40))


class SourceBinding(Base):
    __tablename__ = "source_bindings"
    __table_args__ = (
        sa.UniqueConstraint("id", "source_id", name="uq_source_bindings_source_identity"),
        sa.CheckConstraint(
            "(company_id IS NOT NULL) <> (offer_id IS NOT NULL)", name="binding_one_subject",
        ),
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid4)
    source_id: Mapped[UUID] = mapped_column(sa.ForeignKey("sources.id"), index=True)
    company_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("companies.id"), index=True)
    offer_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("offers.id"), index=True)
    current_url: Mapped[str] = mapped_column(sa.Text)
    previous_urls: Mapped[list[str]] = mapped_column(JSONB, server_default=sa.text("'[]'::jsonb"))
    last_attempt_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    last_attempt_result: Mapped[str | None] = mapped_column(sa.String(40))

    source: Mapped[Source] = relationship()
    company: Mapped[Company | None] = relationship(back_populates="source_bindings")
    offer: Mapped[Offer | None] = relationship(back_populates="source_bindings")
    keys: Mapped[list["SourceBindingKey"]] = relationship(order_by="SourceBindingKey.external_key")


class SourceBindingKey(Base):
    """One namespace for native external keys and verified canonical URL aliases."""

    __tablename__ = "source_binding_keys"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["binding_id", "source_id"], ["source_bindings.id", "source_bindings.source_id"],
            name="fk_source_binding_keys_binding_source",
        ),
    )

    source_id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    external_key: Mapped[str] = mapped_column(sa.String(1000), primary_key=True)
    binding_id: Mapped[UUID] = mapped_column(sa.Uuid, index=True)


class Contact(Base):
    __tablename__ = "contacts"

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid4)
    company_id: Mapped[UUID] = mapped_column(sa.ForeignKey("companies.id"), index=True)
    kind: Mapped[str] = mapped_column(sa.String(24))
    value: Mapped[str] = mapped_column(sa.Text)
    label: Mapped[str | None] = mapped_column(sa.Text)
    source_binding_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("source_bindings.id"), index=True)
    source_url: Mapped[str | None] = mapped_column(sa.Text)
    observed_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))

    company: Mapped[Company] = relationship(back_populates="contacts")


class Fact(Base):
    """One version of a condition on a company, offer, or delivery scope.

    Numeric quantities use decimal strings. Price and delivery_tariff use the keys
    kind, amount, amount_to, currency, unit. minimum_order, package_weight and
    pickup_minimum use value and unit, plus value_kg when known. A threshold
    (free_delivery_threshold) adds kind (money or quantity), currency and caveat.
    delivery_coverage is true for an asserted rule, including an asserted exclusion.
    delivery_lead_time uses minimum, maximum, unit, day_basis, starts_at and ends_at.
    delivery_schedule uses days, frequency, windows and order_cutoff.
    office_address and pickup_address carry the reported address as a string.
    The wholesale kind stores a JSON boolean. Absence of a fact denotes unknown.
    """

    __tablename__ = "facts"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["delivery_rule_id", "offer_id"], ["delivery_rules.id", "delivery_rules.offer_id"],
            name="fk_facts_delivery_rule_offer",
        ),
        sa.CheckConstraint(
            "(company_id IS NOT NULL) <> (offer_id IS NOT NULL)", name="fact_one_subject",
        ),
        sa.CheckConstraint("delivery_rule_id IS NULL OR offer_id IS NOT NULL", name="fact_delivery_has_offer"),
        sa.CheckConstraint("origin IN ('source', 'manual')", name="fact_origin"),
        sa.CheckConstraint("jsonb_typeof(value) <> 'null'", name="fact_value_present"),
        sa.CheckConstraint(
            "status IN ('current', 'disputed', 'superseded', 'withdrawn')", name="fact_status",
        ),
        sa.CheckConstraint("kind <> 'wholesale' OR jsonb_typeof(value) = 'boolean'", name="fact_wholesale_value"),
        sa.CheckConstraint(
            """
            kind <> 'price' OR COALESCE(
                CASE value->>'kind'
                    WHEN 'unknown' THEN true
                    WHEN 'on_request' THEN true
                    ELSE value->>'kind' IN ('fixed', 'estimate', 'from', 'range')
                         AND value->>'amount' ~ '^[0-9]+([.][0-9]+)?$'
                         AND value->>'currency' ~ '^[A-Z]{3}$'
                         AND value->>'unit' <> ''
                         AND (value->>'kind' <> 'range' OR value->>'amount_to' ~ '^[0-9]+([.][0-9]+)?$')
                END, false
            )
            """,
            name="fact_price_value",
        ),
        sa.Index(
            "uq_facts_company_current", "company_id", "kind", "scope_key", unique=True,
            postgresql_where=sa.text("company_id IS NOT NULL AND status IN ('current', 'disputed')"),
        ),
        sa.Index(
            "uq_facts_offer_current", "offer_id", "delivery_rule_id", "kind", "scope_key", unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=sa.text("offer_id IS NOT NULL AND status IN ('current', 'disputed')"),
        ),
        sa.Index("ix_facts_delivery_rule_id", "delivery_rule_id"),
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid4)
    company_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("companies.id"), index=True)
    offer_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("offers.id"), index=True)
    delivery_rule_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    kind: Mapped[str] = mapped_column(sa.String(64))
    scope_key: Mapped[str] = mapped_column(sa.String(160), server_default="")
    value: Mapped[Any] = mapped_column(JSONB, nullable=False)
    original_text: Mapped[str | None] = mapped_column(sa.Text)
    origin: Mapped[str] = mapped_column(sa.String(16), server_default="source")
    status: Mapped[str] = mapped_column(sa.String(16), server_default="current")
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=sa.func.now())
    last_confirmed_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))

    company: Mapped[Company | None] = relationship(back_populates="facts")
    offer: Mapped[Offer | None] = relationship(back_populates="facts")
    evidence: Mapped[list["FactEvidence"]] = relationship(
        back_populates="fact", order_by=lambda: (FactEvidence.observed_at.desc(), FactEvidence.id),
        passive_deletes="all",
    )
    active_evidence: Mapped[list["FactEvidence"]] = relationship(
        primaryjoin=lambda: sa.and_(Fact.id == FactEvidence.fact_id, catalog_evidence_is_active()),
        order_by=lambda: (FactEvidence.observed_at.desc(), FactEvidence.id),
        viewonly=True,
    )


class FactEvidence(Base):
    __tablename__ = "fact_evidence"

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid4)
    fact_id: Mapped[UUID] = mapped_column(sa.ForeignKey("facts.id"), index=True)
    source_binding_id: Mapped[UUID] = mapped_column(sa.ForeignKey("source_bindings.id"), index=True)
    url: Mapped[str] = mapped_column(sa.Text)
    excerpt: Mapped[str] = mapped_column(sa.Text)
    observed_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    adapter_version: Mapped[str] = mapped_column(sa.String(80))

    fact: Mapped[Fact] = relationship(back_populates="evidence")
    source_binding: Mapped[SourceBinding] = relationship()


def catalog_evidence_is_active():
    """Keep imported snapshots and the latest per-page statement for legacy conditions."""
    fact = Fact.__table__.alias("witness_fact")
    newer = FactEvidence.__table__.alias("newer_witness")
    latest_legacy_witness = ~sa.select(1).where(
        newer.c.fact_id == FactEvidence.fact_id,
        newer.c.source_binding_id == FactEvidence.source_binding_id,
        sa.tuple_(newer.c.observed_at, newer.c.id) > sa.tuple_(FactEvidence.observed_at, FactEvidence.id),
    ).correlate(FactEvidence).exists()
    return sa.select(1).select_from(SourceBinding, fact).where(
        SourceBinding.id == FactEvidence.source_binding_id,
        fact.c.id == FactEvidence.fact_id,
        sa.or_(
            FactEvidence.observed_at == SourceBinding.last_success_at,
            sa.and_(
                fact.c.status == "current",
                sa.or_(
                    fact.c.last_confirmed_at.is_(None),
                    sa.and_(
                        SourceBinding.last_success_at.is_(None),
                        FactEvidence.observed_at == fact.c.last_confirmed_at,
                    ),
                ),
                latest_legacy_witness,
            ),
        ),
    ).correlate(FactEvidence).exists()
