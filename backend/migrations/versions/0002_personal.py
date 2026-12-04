"""Buyer accounts, browser sessions and personal records."""

from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "buyers",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("username", sa.String(80), nullable=False, unique=True),
        sa.Column("display_name", sa.String(160), nullable=False),
        sa.Column("password_hash", sa.LargeBinary(), nullable=False),
    )
    op.create_table(
        "buyer_sessions",
        sa.Column("token_digest", sa.String(64), primary_key=True),
        sa.Column("buyer_id", sa.Uuid(), sa.ForeignKey("buyers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_buyer_sessions_buyer_id", "buyer_sessions", ["buyer_id"])
    op.create_table(
        "buyer_selections",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("buyer_id", sa.Uuid(), sa.ForeignKey("buyers.id", ondelete="CASCADE"), nullable=False, unique=True),
    )
    op.create_table(
        "selection_items",
        sa.Column("selection_id", sa.Uuid(), sa.ForeignKey("buyer_selections.id", ondelete="CASCADE"), nullable=False),
        sa.Column("offer_id", sa.Uuid(), sa.ForeignKey("offers.id"), nullable=False),
        sa.PrimaryKeyConstraint("selection_id", "offer_id"),
    )
    op.create_index("ix_selection_items_offer_id", "selection_items", ["offer_id"])
    op.create_table(
        "buyer_contact_statuses",
        sa.Column("buyer_id", sa.Uuid(), sa.ForeignKey("buyers.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("supplier_product_id", sa.Uuid(), sa.ForeignKey("supplier_products.id"), primary_key=True),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('not_contacted', 'in_contact', 'no_response', 'ready', 'declined')",
            name="buyer_contact_status_valid",
        ),
    )
    op.create_index("ix_buyer_contact_statuses_product", "buyer_contact_statuses", ["supplier_product_id"])
    op.create_table(
        "supplier_comments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("supplier_id", sa.Uuid(), sa.ForeignKey("companies.id"), nullable=False),
        sa.Column("text", sa.String(600), nullable=False),
        sa.Column("submission_key", sa.String(64), nullable=False),
        sa.Column("rate_actor", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("length(btrim(text)) > 0", name="supplier_comment_not_empty"),
        sa.UniqueConstraint("supplier_id", "submission_key", name="uq_supplier_comments_submission"),
    )
    op.create_index("ix_supplier_comments_rate", "supplier_comments", ["rate_actor", "created_at"])
    op.create_foreign_key("fk_category_author", "categories", "buyers", ["author_id"], ["id"])
    op.create_foreign_key("fk_manual_candidate_author", "manual_candidates", "buyers", ["author_id"], ["id"])
    op.create_table(
        "manual_candidate_payloads",
        sa.Column("candidate_id", sa.Uuid(), sa.ForeignKey("manual_candidates.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("request_digest", sa.String(64), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("manual_candidate_payloads")
    op.drop_constraint("fk_manual_candidate_author", "manual_candidates", type_="foreignkey")
    op.drop_constraint("fk_category_author", "categories", type_="foreignkey")
    # Keep public catalog rows readable on 0001, which has no buyer accounts.
    op.execute("UPDATE manual_candidates SET author_id = NULL WHERE author_id IS NOT NULL")
    op.execute("UPDATE categories SET author_id = NULL WHERE author_id IS NOT NULL")
    op.drop_table("supplier_comments")
    op.drop_table("buyer_contact_statuses")
    op.drop_table("selection_items")
    op.drop_table("buyer_selections")
    op.drop_table("buyer_sessions")
    op.drop_table("buyers")
