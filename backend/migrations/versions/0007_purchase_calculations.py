"""Save the latest purchase calculation and scoped buyer answers."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "purchase_calculations",
        sa.Column("order_id", sa.Uuid(), sa.ForeignKey("purchase_orders.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("id", sa.Uuid(), nullable=False, unique=True),
        sa.Column("revision", sa.BigInteger(), nullable=False),
        sa.Column("calculated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("format_version", sa.SmallInteger(), nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.CheckConstraint("revision >= 1", name="purchase_calculation_revision"),
        sa.CheckConstraint("format_version >= 1", name="purchase_calculation_format"),
    )
    op.create_table(
        "purchase_quotes",
        sa.Column("order_id", sa.Uuid(), sa.ForeignKey("purchase_orders.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("target_id", sa.Uuid(), primary_key=True),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("author_id", sa.Uuid(), sa.ForeignKey("buyers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("calculation_id", sa.Uuid(), nullable=False),
        sa.Column("variant_id", sa.Uuid()),
        sa.Column("needed_by", sa.Date()),
        sa.Column("answered_on", sa.Date()),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("context", JSONB, nullable=False),
        sa.Column("terms", JSONB, nullable=False),
        sa.CheckConstraint(
            "(kind IN ('item', 'shipment') AND variant_id IS NOT NULL) OR (kind = 'offer' AND variant_id IS NULL)",
            name="purchase_quote_kind_variant",
        ),
    )


def downgrade() -> None:
    op.drop_table("purchase_quotes")
    op.drop_table("purchase_calculations")
