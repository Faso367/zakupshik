"""Record operator decisions on pending source observations."""

from alembic import op
import sqlalchemy as sa

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("dedup_reviews", sa.Column("resolved_company_id", sa.Uuid(), nullable=True))
    op.add_column("dedup_reviews", sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key(
        "fk_dedup_reviews_resolved_company", "dedup_reviews", "companies", ["resolved_company_id"], ["id"],
    )
    op.create_check_constraint(
        "dedup_review_resolution", "dedup_reviews", "(resolved_company_id IS NULL) = (resolved_at IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("dedup_review_resolution", "dedup_reviews", type_="check")
    op.drop_constraint("fk_dedup_reviews_resolved_company", "dedup_reviews", type_="foreignkey")
    op.drop_column("dedup_reviews", "resolved_at")
    op.drop_column("dedup_reviews", "resolved_company_id")
