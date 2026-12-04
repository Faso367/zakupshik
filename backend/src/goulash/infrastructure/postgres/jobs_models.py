"""PostgreSQL records for jobs, attempts, and weekly enrollment."""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from goulash.infrastructure.postgres.base import Base


class WeeklyRun(Base):
    __tablename__ = "weekly_runs"
    __table_args__ = (
        sa.CheckConstraint(
            "state IN ('queued', 'running', 'succeeded', 'partial', 'failed')", name="weekly_run_state",
        ),
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid4)
    run_key: Mapped[str] = mapped_column(sa.String(64), unique=True)
    state: Mapped[str] = mapped_column(sa.String(16), server_default="queued")
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=sa.func.now())
    started_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))


class RefreshJob(Base):
    __tablename__ = "refresh_jobs"
    __table_args__ = (
        sa.CheckConstraint(
            "state IN ('queued', 'running', 'succeeded', 'partial', 'failed')", name="refresh_job_state",
        ),
        sa.CheckConstraint(
            "(kind = 'refresh' AND company_id IS NOT NULL AND source_id IS NULL AND weekly_run_id IS NULL)"
            " OR (kind = 'discovery' AND company_id IS NULL AND source_id IS NOT NULL AND weekly_run_id IS NOT NULL)",
            name="refresh_job_target",
        ),
        sa.CheckConstraint(
            "(state = 'running') = (active_token IS NOT NULL AND lease_expires_at IS NOT NULL)"
            " AND (active_token IS NULL) = (lease_expires_at IS NULL)",
            name="refresh_job_lease",
        ),
        sa.UniqueConstraint("weekly_run_id", "source_id", name="uq_refresh_discovery_source"),
        sa.Index(
            "uq_refresh_active_company", "company_id", unique=True,
            postgresql_where=sa.text("kind = 'refresh' AND state IN ('queued', 'running')"),
        ),
        sa.Index(
            "ix_refresh_jobs_available", "state", "available_at", "created_at",
            postgresql_where=sa.text("state IN ('queued', 'running')"),
        ),
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid4)
    kind: Mapped[str] = mapped_column(sa.String(16))
    state: Mapped[str] = mapped_column(sa.String(16), server_default="queued")
    company_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("companies.id"), index=True)
    source_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("sources.id"), index=True)
    weekly_run_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("weekly_runs.id"), index=True)
    manual_priority: Mapped[bool] = mapped_column(sa.Boolean, server_default=sa.false())
    binding_ids: Mapped[list[UUID] | None] = mapped_column(ARRAY(sa.Uuid))
    attempt_count: Mapped[int] = mapped_column(server_default="0")
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=sa.func.now())
    available_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=sa.func.now())
    started_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    active_token: Mapped[UUID | None] = mapped_column(sa.Uuid)
    lease_expires_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(sa.String(64))


class RefreshAttempt(Base):
    __tablename__ = "refresh_attempts"
    __table_args__ = (
        sa.UniqueConstraint("job_id", "number", name="uq_refresh_attempt_number"),
        sa.CheckConstraint(
            "state IN ('running', 'succeeded', 'partial', 'failed', 'retry', 'expired')",
            name="refresh_attempt_state",
        ),
    )

    token: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid4)
    job_id: Mapped[UUID] = mapped_column(sa.ForeignKey("refresh_jobs.id"), index=True)
    number: Mapped[int]
    state: Mapped[str] = mapped_column(sa.String(16))
    started_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    results: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=sa.text("'[]'::jsonb"))


class WeeklyRunCompany(Base):
    __tablename__ = "weekly_run_companies"

    weekly_run_id: Mapped[UUID] = mapped_column(sa.ForeignKey("weekly_runs.id"), primary_key=True)
    company_id: Mapped[UUID] = mapped_column(sa.ForeignKey("companies.id"), primary_key=True)
    job_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("refresh_jobs.id"), index=True)
    skipped: Mapped[bool] = mapped_column(sa.Boolean, server_default=sa.false())


class WeeklyDiscoverySource(Base):
    """An explicitly configured discovery entry point for an existing source."""

    __tablename__ = "weekly_discovery_sources"

    source_id: Mapped[UUID] = mapped_column(sa.ForeignKey("sources.id"), primary_key=True)
    url: Mapped[str] = mapped_column(sa.Text)


class DedupReview(Base):
    __tablename__ = "dedup_reviews"
    __table_args__ = (
        sa.CheckConstraint(
            "(resolved_company_id IS NULL) = (resolved_at IS NULL)", name="dedup_review_resolution",
        ),
    )

    source_id: Mapped[UUID] = mapped_column(sa.ForeignKey("sources.id"), primary_key=True)
    external_key: Mapped[str] = mapped_column(sa.String(1000), primary_key=True)
    reason: Mapped[str] = mapped_column(sa.String(64))
    first_seen_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=sa.func.now())
    last_seen_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=sa.func.now())
    resolved_company_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("companies.id"))
    resolved_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
