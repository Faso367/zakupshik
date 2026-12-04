from collections.abc import Collection
from datetime import timedelta
from hashlib import sha256
from math import ceil
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.orm import Session

from goulash.application.comments import (
    COMMENT_RATE_LIMIT,
    COMMENT_RATE_SECONDS,
    Comment,
    CommentKeyConflict,
    CommentRateExceeded,
    PostedComment,
)
from goulash.infrastructure.postgres.catalog_store import public_company_id

public_comments = sa.Table(
    "supplier_comments",
    sa.MetaData(),
    sa.Column("id", sa.Uuid, primary_key=True),
    sa.Column("supplier_id", sa.Uuid, nullable=False),
    sa.Column("text", sa.String(600), nullable=False),
    sa.Column("submission_key", sa.String(64), nullable=False),
    sa.Column("rate_actor", sa.String(64), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
)


def comment_counts(db: Session, supplier_ids: Collection[UUID]) -> dict[UUID, int]:
    if not supplier_ids:
        return {}
    rows = db.execute(
        sa.select(public_comments.c.supplier_id, sa.func.count())
        .where(public_comments.c.supplier_id.in_(supplier_ids))
        .group_by(public_comments.c.supplier_id)
    )
    return {supplier_id: count for supplier_id, count in rows}


def moved_submission_key(supplier_id: UUID, key: str) -> str:
    if key.startswith("merge:"):
        return key
    digest = sha256(f"{supplier_id}:{key}".encode()).hexdigest()
    return "merge:" + digest[:58]


class PostgresCommentStore:
    def __init__(self, db: Session):
        self.db = db

    def list_comments(self, supplier_id: UUID) -> list[Comment] | None:
        supplier_id = public_company_id(self.db, supplier_id)
        if supplier_id is None:
            return None
        rows = self.db.execute(
            sa.select(public_comments.c.id, public_comments.c.text, public_comments.c.created_at)
            .where(public_comments.c.supplier_id == supplier_id)
            .order_by(public_comments.c.created_at, public_comments.c.id)
        )
        return [Comment(row.id, row.text, row.created_at) for row in rows]

    def _lock(self, key: str) -> None:
        self.db.execute(sa.select(sa.func.pg_advisory_xact_lock(sa.func.hashtextextended(key, 0))))

    def _check_rate(self, rate_actor: str) -> None:
        self._lock(f"comment-rate:{rate_actor}")
        now = self.db.scalar(sa.select(sa.func.clock_timestamp()))
        window = timedelta(seconds=COMMENT_RATE_SECONDS)
        oldest = self.db.scalar(
            sa.select(public_comments.c.created_at)
            .where(public_comments.c.rate_actor == rate_actor, public_comments.c.created_at > now - window)
            .order_by(public_comments.c.created_at.desc())
            .offset(COMMENT_RATE_LIMIT - 1).limit(1)
        )
        if oldest is not None:
            raise CommentRateExceeded(max(1, ceil((oldest + window - now).total_seconds())))

    def post_comment(
        self, supplier_id: UUID, key: str, text: str, rate_actor: str
    ) -> PostedComment | None:
        canonical_id = public_company_id(self.db, supplier_id, lock=True)
        if canonical_id is None:
            return None
        if canonical_id != supplier_id:
            key = moved_submission_key(supplier_id, key)
        supplier_id = canonical_id
        self._lock(f"comment-submission:{supplier_id}:{key}")
        existing = self.db.execute(
            sa.select(public_comments.c.id, public_comments.c.text, public_comments.c.created_at)
            .where(public_comments.c.supplier_id == supplier_id, public_comments.c.submission_key == key)
        ).one_or_none()
        if existing is None:
            self._check_rate(rate_actor)
            row = self.db.execute(
                public_comments.insert()
                .values(
                    id=uuid4(), supplier_id=supplier_id, text=text, submission_key=key,
                    rate_actor=rate_actor, created_at=sa.func.clock_timestamp(),
                )
                .returning(public_comments.c.id, public_comments.c.text, public_comments.c.created_at)
            ).one()
        else:
            if existing.text != text:
                raise CommentKeyConflict
            row = existing
        count = comment_counts(self.db, [supplier_id])[supplier_id]
        self.db.commit()
        return PostedComment(Comment(row.id, row.text, row.created_at), count, created=existing is None)
