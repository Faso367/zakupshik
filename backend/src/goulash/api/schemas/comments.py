from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

from goulash.application.comments import COMMENT_LIMIT


class CreateComment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=COMMENT_LIMIT, pattern=r"^[^\x00]+$")
    ]


class CommentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    text: str
    created_at: datetime


class CommentsResponse(BaseModel):
    comments: list[CommentResponse]
    count: int


class PostedCommentResponse(BaseModel):
    comment: CommentResponse
    count: int
