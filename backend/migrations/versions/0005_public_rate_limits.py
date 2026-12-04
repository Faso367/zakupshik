"""Store expiring public write counters keyed by a schema-local secret."""

from alembic import op
import sqlalchemy as sa

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "public_rate_limit_settings",
        sa.Column("singleton", sa.Boolean(), primary_key=True),
        sa.Column("key", sa.LargeBinary(), nullable=False),
        sa.CheckConstraint("singleton", name="public_rate_limit_singleton"),
    )
    op.execute(
        "INSERT INTO public_rate_limit_settings (singleton, key) "
        "VALUES (true, uuid_send(gen_random_uuid()) || uuid_send(gen_random_uuid()))",
    )
    op.create_table(
        "public_rate_limit_windows",
        sa.Column("scope", sa.String(16), primary_key=True),
        sa.Column("subject", sa.LargeBinary(), primary_key=True),
        sa.Column("attempts", sa.BigInteger(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_public_rate_limit_windows_expires_at", "public_rate_limit_windows", ["expires_at"])


def downgrade() -> None:
    op.drop_table("public_rate_limit_windows")
    op.drop_table("public_rate_limit_settings")
