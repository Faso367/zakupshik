"""Refresh queue, leases, weekly runs and deduplication review."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'weekly_runs',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('run_key', sa.String(length=64), nullable=False),
        sa.Column('state', sa.String(length=16), server_default='queued', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('summary', postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.CheckConstraint("state IN ('queued', 'running', 'succeeded', 'partial', 'failed')", name='weekly_run_state'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('run_key'),
    )
    op.create_table(
        'dedup_reviews',
        sa.Column('source_id', sa.Uuid(), nullable=False),
        sa.Column('external_key', sa.String(length=1000), nullable=False),
        sa.Column('reason', sa.String(length=64), nullable=False),
        sa.Column('first_seen_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('last_seen_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['source_id'], ['sources.id'], ),
        sa.PrimaryKeyConstraint('source_id', 'external_key'),
    )
    op.create_table(
        'refresh_jobs',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('kind', sa.String(length=16), nullable=False),
        sa.Column('state', sa.String(length=16), server_default='queued', nullable=False),
        sa.Column('company_id', sa.Uuid(), nullable=True),
        sa.Column('source_id', sa.Uuid(), nullable=True),
        sa.Column('weekly_run_id', sa.Uuid(), nullable=True),
        sa.Column('manual_priority', sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column('binding_ids', postgresql.ARRAY(sa.Uuid()), nullable=True),
        sa.Column('attempt_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('available_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('active_token', sa.Uuid(), nullable=True),
        sa.Column('lease_expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('error', sa.String(length=64), nullable=True),
        sa.CheckConstraint("(kind = 'refresh' AND company_id IS NOT NULL AND source_id IS NULL AND weekly_run_id IS NULL) OR (kind = 'discovery' AND company_id IS NULL AND source_id IS NOT NULL AND weekly_run_id IS NOT NULL)", name='refresh_job_target'),
        sa.CheckConstraint("(state = 'running') = (active_token IS NOT NULL AND lease_expires_at IS NOT NULL) AND (active_token IS NULL) = (lease_expires_at IS NULL)", name='refresh_job_lease'),
        sa.CheckConstraint("state IN ('queued', 'running', 'succeeded', 'partial', 'failed')", name='refresh_job_state'),
        sa.ForeignKeyConstraint(['company_id'], ['companies.id'], ),
        sa.ForeignKeyConstraint(['source_id'], ['sources.id'], ),
        sa.ForeignKeyConstraint(['weekly_run_id'], ['weekly_runs.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('weekly_run_id', 'source_id', name='uq_refresh_discovery_source'),
    )
    op.create_index('ix_refresh_jobs_available', 'refresh_jobs', ['state', 'available_at', 'created_at'], unique=False, postgresql_where=sa.text("state IN ('queued', 'running')"))
    op.create_index(op.f('ix_refresh_jobs_company_id'), 'refresh_jobs', ['company_id'], unique=False)
    op.create_index(op.f('ix_refresh_jobs_source_id'), 'refresh_jobs', ['source_id'], unique=False)
    op.create_index(op.f('ix_refresh_jobs_weekly_run_id'), 'refresh_jobs', ['weekly_run_id'], unique=False)
    op.create_index('uq_refresh_active_company', 'refresh_jobs', ['company_id'], unique=True, postgresql_where=sa.text("kind = 'refresh' AND state IN ('queued', 'running')"))
    op.create_table(
        'weekly_discovery_sources',
        sa.Column('source_id', sa.Uuid(), nullable=False),
        sa.Column('url', sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(['source_id'], ['sources.id'], ),
        sa.PrimaryKeyConstraint('source_id'),
    )
    op.create_table(
        'refresh_attempts',
        sa.Column('token', sa.Uuid(), nullable=False),
        sa.Column('job_id', sa.Uuid(), nullable=False),
        sa.Column('number', sa.Integer(), nullable=False),
        sa.Column('state', sa.String(length=16), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('results', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.CheckConstraint("state IN ('running', 'succeeded', 'partial', 'failed', 'retry', 'expired')", name='refresh_attempt_state'),
        sa.ForeignKeyConstraint(['job_id'], ['refresh_jobs.id'], ),
        sa.PrimaryKeyConstraint('token'),
        sa.UniqueConstraint('job_id', 'number', name='uq_refresh_attempt_number'),
    )
    op.create_index(op.f('ix_refresh_attempts_job_id'), 'refresh_attempts', ['job_id'], unique=False)
    op.create_table(
        'weekly_run_companies',
        sa.Column('weekly_run_id', sa.Uuid(), nullable=False),
        sa.Column('company_id', sa.Uuid(), nullable=False),
        sa.Column('job_id', sa.Uuid(), nullable=True),
        sa.Column('skipped', sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.ForeignKeyConstraint(['company_id'], ['companies.id'], ),
        sa.ForeignKeyConstraint(['job_id'], ['refresh_jobs.id'], ),
        sa.ForeignKeyConstraint(['weekly_run_id'], ['weekly_runs.id'], ),
        sa.PrimaryKeyConstraint('weekly_run_id', 'company_id'),
    )
    op.create_index(op.f('ix_weekly_run_companies_job_id'), 'weekly_run_companies', ['job_id'], unique=False)


def downgrade() -> None:
    op.drop_table('weekly_run_companies')
    op.drop_table('refresh_attempts')
    op.drop_table('weekly_discovery_sources')
    op.drop_table('refresh_jobs')
    op.drop_table('dedup_reviews')
    op.drop_table('weekly_runs')
