"""Freeze confirmed purchase plans and record completed deals."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("purchase_request_keys", sa.Column("response", JSONB))
    op.create_table(
        "purchase_confirmations",
        sa.Column("order_id", sa.Uuid(), sa.ForeignKey("purchase_orders.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("calculation_id", sa.Uuid(), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("variant", JSONB, nullable=False),
    )
    op.create_table(
        "purchase_deals",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "order_id", sa.Uuid(), sa.ForeignKey("purchase_confirmations.order_id", ondelete="CASCADE"),
            nullable=False, unique=True,
        ),
        sa.Column("received_on", sa.Date(), nullable=False),
        sa.Column("payload", JSONB, nullable=False),
    )


def downgrade() -> None:
    # Keep the check and DDL in the same transaction so an active API process
    # cannot write a new confirmation or lifecycle key between them.
    op.execute("LOCK TABLE purchase_request_keys, purchase_confirmations, purchase_deals IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM purchase_confirmations)
                OR EXISTS (SELECT 1 FROM purchase_request_keys WHERE action IN ('confirm', 'receive', 'repeat'))
            THEN
                RAISE EXCEPTION 'Cannot downgrade 0008 while purchase confirmations or lifecycle request keys exist'
                    USING ERRCODE = 'check_violation';
            END IF;
        END
        $$
    """)
    op.drop_table("purchase_deals")
    op.drop_table("purchase_confirmations")
    op.drop_column("purchase_request_keys", "response")
