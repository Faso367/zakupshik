"""PostgreSQL tables for buyer-owned purchase drafts."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from goulash.infrastructure.postgres.base import Base
from goulash.infrastructure.postgres.session import buyers


class PurchaseUnitRow(Base):
    __tablename__ = "purchase_units"
    __table_args__ = (
        sa.CheckConstraint("dimension IN ('mass', 'volume', 'count', 'package')", name="purchase_unit_dimension"),
        sa.CheckConstraint("decimal_places BETWEEN 0 AND 6", name="purchase_unit_decimal_places"),
        sa.CheckConstraint(
            "(dimension = 'package' AND base_unit IS NULL AND scale_to_base IS NULL) OR "
            "(dimension <> 'package' AND base_unit IS NOT NULL AND scale_to_base IS NOT NULL AND scale_to_base > 0)",
            name="purchase_unit_scale",
        ),
    )

    code: Mapped[str] = mapped_column(sa.String(24), primary_key=True)
    label: Mapped[str] = mapped_column(sa.String(80))
    dimension: Mapped[str] = mapped_column(sa.String(16))
    decimal_places: Mapped[int] = mapped_column(sa.SmallInteger)
    base_unit: Mapped[str | None] = mapped_column(sa.String(24))
    scale_to_base: Mapped[Decimal | None] = mapped_column(sa.Numeric(18, 6))
    search_terms: Mapped[list[str]] = mapped_column(sa.ARRAY(sa.Text))
    display_order: Mapped[int] = mapped_column(sa.SmallInteger)


class PurchaseOrderRow(Base):
    __tablename__ = "purchase_orders"
    __table_args__ = (
        sa.CheckConstraint("status IN ('draft', 'awaiting_delivery', 'received')", name="purchase_order_status"),
        sa.CheckConstraint("revision >= 1", name="purchase_order_revision"),
        sa.Index("ix_purchase_orders_buyer_updated_id", "buyer_id", "updated_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid4)
    buyer_id: Mapped[UUID] = mapped_column(sa.ForeignKey(buyers.c.id, ondelete="CASCADE"))
    territory_code: Mapped[str | None] = mapped_column(sa.String(80))
    address: Mapped[str | None] = mapped_column(sa.String(500))
    needed_by: Mapped[date | None] = mapped_column(sa.Date)
    status: Mapped[str] = mapped_column(sa.String(24), server_default="draft")
    revision: Mapped[int] = mapped_column(sa.BigInteger, server_default="1")
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=sa.func.clock_timestamp())
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.clock_timestamp(), onupdate=sa.func.clock_timestamp(),
    )

    items: Mapped[list["PurchaseItemRow"]] = relationship(
        order_by="PurchaseItemRow.position", cascade="all, delete-orphan", passive_deletes=True,
    )


class PurchaseItemRow(Base):
    __tablename__ = "purchase_items"
    __table_args__ = (
        sa.CheckConstraint("position >= 0", name="purchase_item_position"),
        sa.CheckConstraint("quantity > 0 AND quantity <> 'NaN'", name="purchase_item_quantity"),
        sa.UniqueConstraint("order_id", "position", name="uq_purchase_item_order_position",
                            deferrable=True, initially="DEFERRED"),
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(sa.ForeignKey("purchase_orders.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(sa.Integer)
    # Keep the user's selection when the referenced catalog row is withdrawn.
    category_id: Mapped[UUID] = mapped_column(sa.Uuid)
    product_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    description: Mapped[str | None] = mapped_column(sa.String(500))
    quantity: Mapped[Decimal] = mapped_column(sa.Numeric(18, 6))
    unit: Mapped[str] = mapped_column(sa.ForeignKey("purchase_units.code"))


class PurchaseRequestRow(Base):
    __tablename__ = "purchase_request_keys"
    __table_args__ = (
        sa.CheckConstraint("octet_length(fingerprint) = 32", name="purchase_request_fingerprint"),
    )

    buyer_id: Mapped[UUID] = mapped_column(sa.ForeignKey(buyers.c.id, ondelete="CASCADE"), primary_key=True)
    action: Mapped[str] = mapped_column(sa.String(24), primary_key=True)
    request_key: Mapped[str] = mapped_column(sa.String(160), primary_key=True)
    fingerprint: Mapped[bytes] = mapped_column(sa.LargeBinary)
    result_id: Mapped[UUID] = mapped_column(sa.Uuid)
    response: Mapped[dict | None] = mapped_column(JSONB)


class PurchaseCalculationRow(Base):
    __tablename__ = "purchase_calculations"
    __table_args__ = (
        sa.CheckConstraint("revision >= 1", name="purchase_calculation_revision"),
        sa.CheckConstraint("format_version >= 1", name="purchase_calculation_format"),
    )

    order_id: Mapped[UUID] = mapped_column(sa.ForeignKey("purchase_orders.id", ondelete="CASCADE"), primary_key=True)
    id: Mapped[UUID] = mapped_column(sa.Uuid, unique=True)
    revision: Mapped[int] = mapped_column(sa.BigInteger)
    calculated_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    format_version: Mapped[int] = mapped_column(sa.SmallInteger)
    payload: Mapped[dict] = mapped_column(JSONB)


class PurchaseQuoteRow(Base):
    __tablename__ = "purchase_quotes"
    __table_args__ = (
        sa.CheckConstraint(
            "(kind IN ('item', 'shipment') AND variant_id IS NOT NULL) OR (kind = 'offer' AND variant_id IS NULL)",
            name="purchase_quote_kind_variant",
        ),
    )

    order_id: Mapped[UUID] = mapped_column(sa.ForeignKey("purchase_orders.id", ondelete="CASCADE"), primary_key=True)
    target_id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    kind: Mapped[str] = mapped_column(sa.String(12))
    author_id: Mapped[UUID] = mapped_column(sa.ForeignKey(buyers.c.id, ondelete="CASCADE"))
    calculation_id: Mapped[UUID] = mapped_column(sa.Uuid)
    variant_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    needed_by: Mapped[date | None] = mapped_column(sa.Date)
    answered_on: Mapped[date | None] = mapped_column(sa.Date)
    recorded_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    context: Mapped[dict] = mapped_column(JSONB)
    terms: Mapped[dict] = mapped_column(JSONB)


class PurchaseConfirmationRow(Base):
    __tablename__ = "purchase_confirmations"

    order_id: Mapped[UUID] = mapped_column(sa.ForeignKey("purchase_orders.id", ondelete="CASCADE"), primary_key=True)
    calculation_id: Mapped[UUID] = mapped_column(sa.Uuid)
    confirmed_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    variant: Mapped[dict] = mapped_column(JSONB)


class PurchaseDealRow(Base):
    __tablename__ = "purchase_deals"

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    order_id: Mapped[UUID] = mapped_column(sa.ForeignKey("purchase_confirmations.order_id", ondelete="CASCADE"), unique=True)
    received_on: Mapped[date] = mapped_column(sa.Date)
    payload: Mapped[dict] = mapped_column(JSONB)
