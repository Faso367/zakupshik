"""Shared fixed-window counters for public writes."""

from datetime import datetime, timedelta
from hmac import digest
from math import ceil

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from goulash.infrastructure.postgres.base import Base

rate_limit_settings = sa.Table(
    "public_rate_limit_settings",
    Base.metadata,
    sa.Column("singleton", sa.Boolean, primary_key=True),
    sa.Column("key", sa.LargeBinary, nullable=False),
    sa.CheckConstraint("singleton", name="public_rate_limit_singleton"),
)

rate_limit_windows = sa.Table(
    "public_rate_limit_windows",
    Base.metadata,
    sa.Column("scope", sa.String(16), primary_key=True),
    sa.Column("subject", sa.LargeBinary, primary_key=True),
    sa.Column("attempts", sa.BigInteger, nullable=False),
    sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False, index=True),
)

CLEANUP_BATCH_SIZE = 128


def _seconds_until(expires_at: datetime, now: datetime) -> int:
    return max(1, ceil((expires_at - now).total_seconds()))


class RateLimitWindows:
    def __init__(self, db: Session, *, serialize_manual_admission: bool = False):
        self.db = db
        statement = sa.select(rate_limit_settings.c.key)
        if serialize_manual_admission:
            # Keep the capacity check and the job insertion in one critical
            # section per schema. Login uses an ordinary MVCC read of the key.
            statement = statement.with_for_update()
        self.key = db.execute(statement).scalar_one()

    def _subject(self, scope: str, identity: str) -> bytes:
        return digest(self.key, f"{scope}:{identity}".encode(), "sha256")

    def record(self, scope: str, identity: str, window: timedelta, limit: int) -> int:
        """Record one attempt, even above budget, and return seconds to retry or zero."""
        columns = rate_limit_windows.c
        started = sa.func.statement_timestamp()
        expired = columns.expires_at <= started
        row = self.db.execute(
            insert(rate_limit_windows)
            .values(scope=scope, subject=self._subject(scope, identity), attempts=1, expires_at=started + window)
            .on_conflict_do_update(
                index_elements=[columns.scope, columns.subject],
                set_={
                    "attempts": sa.case((expired, 1), else_=columns.attempts + 1),
                    "expires_at": sa.case((expired, started + window), else_=columns.expires_at),
                },
            )
            .returning(columns.attempts, columns.expires_at, sa.func.clock_timestamp().label("checked_at"))
        ).one()
        return _seconds_until(row.expires_at, row.checked_at) if row.attempts > limit else 0

    def retry_after(self, scope: str, identity: str, limit: int) -> int:
        """Read a budget already protected by the manual admission lock."""
        columns = rate_limit_windows.c
        now = sa.func.statement_timestamp()
        row = self.db.execute(
            sa.select(columns.expires_at, now.label("checked_at")).where(
                columns.scope == scope, columns.subject == self._subject(scope, identity),
                columns.attempts >= limit, columns.expires_at > now,
            ),
        ).one_or_none()
        return _seconds_until(row.expires_at, row.checked_at) if row is not None else 0

    def prune_expired(self) -> None:
        columns = rate_limit_windows.c
        expired = (
            sa.select(columns.scope, columns.subject)
            .where(columns.expires_at <= sa.func.statement_timestamp())
            .order_by(columns.expires_at)
            .limit(CLEANUP_BATCH_SIZE)
            .with_for_update(skip_locked=True)
        )
        self.db.execute(rate_limit_windows.delete().where(sa.tuple_(columns.scope, columns.subject).in_(expired)))
