"""Public supplier notes and the rules of an individual submission."""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

COMMENT_LIMIT = 600
COMMENT_RATE_LIMIT = 10
COMMENT_RATE_SECONDS = 60


@dataclass(frozen=True)
class Comment:
    id: UUID
    text: str
    created_at: datetime


@dataclass(frozen=True)
class PostedComment:
    comment: Comment
    count: int
    created: bool


class SupplierNotFound(Exception):
    pass


class CommentRateExceeded(Exception):
    def __init__(self, retry_after: int):
        self.retry_after = retry_after


class CommentKeyConflict(Exception):
    pass


class CommentStore(Protocol):
    def list_comments(self, supplier_id: UUID) -> list[Comment] | None: ...

    def post_comment(
        self, supplier_id: UUID, key: str, text: str, rate_actor: str
    ) -> PostedComment | None: ...


def get_comments(store: CommentStore, supplier_id: UUID) -> list[Comment]:
    comments = store.list_comments(supplier_id)
    if comments is None:
        raise SupplierNotFound
    return comments


def create_comment(
    store: CommentStore, supplier_id: UUID, key: str, text: str, rate_actor: str
) -> PostedComment:
    result = store.post_comment(supplier_id, key, text, rate_actor)
    if result is None:
        raise SupplierNotFound
    return result
