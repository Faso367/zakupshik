"""Add buyer-owned purchase drafts and the unit dictionary."""

from decimal import Decimal

from alembic import op
import sqlalchemy as sa

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    units = op.create_table(
        "purchase_units",
        sa.Column("code", sa.String(24), primary_key=True),
        sa.Column("label", sa.String(80), nullable=False),
        sa.Column("dimension", sa.String(16), nullable=False),
        sa.Column("decimal_places", sa.SmallInteger(), nullable=False),
        sa.Column("base_unit", sa.String(24)),
        sa.Column("scale_to_base", sa.Numeric(18, 6)),
        sa.Column("search_terms", sa.ARRAY(sa.Text()), nullable=False),
        sa.Column("display_order", sa.SmallInteger(), nullable=False),
        sa.CheckConstraint("dimension IN ('mass', 'volume', 'count', 'package')", name="purchase_unit_dimension"),
        sa.CheckConstraint("decimal_places BETWEEN 0 AND 6", name="purchase_unit_decimal_places"),
        sa.CheckConstraint(
            "(dimension = 'package' AND base_unit IS NULL AND scale_to_base IS NULL) OR "
            "(dimension <> 'package' AND base_unit IS NOT NULL AND scale_to_base IS NOT NULL AND scale_to_base > 0)",
            name="purchase_unit_scale",
        ),
    )
    dictionary = (
        ("kg", "Килограмм", "mass", 6, "kg", "1", ["кг", "килограммы", "килограммов"]),
        ("t", "Тонна", "mass", 6, "kg", "1000", ["т", "тонны", "тонн"]),
        ("bag", "Мешок", "package", 0, None, None, ["мешки", "мешков"]),
        ("piece", "Штука", "count", 0, "piece", "1", ["шт", "шт.", "штуки", "штук"]),
        ("g", "Грамм", "mass", 6, "kg", "0.001", ["г", "гр", "граммы", "граммов"]),
        ("l", "Литр", "volume", 6, "l", "1", ["л", "литры", "литров"]),
        ("ml", "Миллилитр", "volume", 6, "l", "0.001", ["мл", "миллилитры", "миллилитров"]),
        ("pack", "Упаковка", "package", 0, None, None, ["уп", "уп.", "упаковки", "упаковок", "пачка"]),
        ("box", "Короб", "package", 0, None, None, ["короба", "коробов", "коробка", "ящик"]),
        ("pallet", "Палета", "package", 0, None, None, ["палеты", "палет", "паллета", "поддон"]),
    )
    for position, (code, label, dimension, places, base, scale, terms) in enumerate(dictionary):
        # A text expression is also supported by Alembic's offline SQL export.
        op.execute(units.insert().values(
            code=op.inline_literal(code), label=op.inline_literal(label), dimension=op.inline_literal(dimension),
            decimal_places=op.inline_literal(places), base_unit=op.inline_literal(base, sa.String()),
            scale_to_base=op.inline_literal(Decimal(scale) if scale is not None else None, sa.Numeric(18, 6)),
            search_terms=op.inline_literal(terms, sa.ARRAY(sa.Text())), display_order=op.inline_literal(position),
        ))

    op.create_table(
        "purchase_orders",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("buyer_id", sa.Uuid(), sa.ForeignKey("buyers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("territory_code", sa.String(80)),
        sa.Column("address", sa.String(500)),
        sa.Column("needed_by", sa.Date()),
        sa.Column("status", sa.String(24), server_default="draft", nullable=False),
        sa.Column("revision", sa.BigInteger(), server_default="1", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.clock_timestamp(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.clock_timestamp(), nullable=False),
        sa.CheckConstraint("status IN ('draft', 'awaiting_delivery', 'received')", name="purchase_order_status"),
        sa.CheckConstraint("revision >= 1", name="purchase_order_revision"),
    )
    op.create_index("ix_purchase_orders_buyer_updated_id", "purchase_orders", ["buyer_id", "updated_at", "id"])

    op.create_table(
        "purchase_items",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("order_id", sa.Uuid(), sa.ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("category_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid()),
        sa.Column("description", sa.String(500)),
        sa.Column("quantity", sa.Numeric(18, 6), nullable=False),
        sa.Column("unit", sa.String(24), sa.ForeignKey("purchase_units.code"), nullable=False),
        sa.CheckConstraint("position >= 0", name="purchase_item_position"),
        sa.CheckConstraint("quantity > 0 AND quantity <> 'NaN'", name="purchase_item_quantity"),
        sa.UniqueConstraint("order_id", "position", name="uq_purchase_item_order_position",
                            deferrable=True, initially="DEFERRED"),
    )

    op.create_table(
        "purchase_request_keys",
        sa.Column("buyer_id", sa.Uuid(), sa.ForeignKey("buyers.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("action", sa.String(24), primary_key=True),
        sa.Column("request_key", sa.String(160), primary_key=True),
        sa.Column("fingerprint", sa.LargeBinary(), nullable=False),
        sa.Column("result_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("octet_length(fingerprint) = 32", name="purchase_request_fingerprint"),
    )


def downgrade() -> None:
    op.drop_table("purchase_request_keys")
    op.drop_table("purchase_items")
    op.drop_table("purchase_orders")
    op.drop_table("purchase_units")
