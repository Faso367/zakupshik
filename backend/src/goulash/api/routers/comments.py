from collections.abc import Awaitable, Callable
from hashlib import sha256
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from goulash.api.errors import validation_error_response
from goulash.api.routers.session import DB, NO_STORE, require_csrf
from goulash.api.schemas.catalog import CatalogError, ErrorDetails
from goulash.api.schemas.comments import CommentResponse, CommentsResponse, CreateComment, PostedCommentResponse
from goulash.api.schemas.community import IdempotencyKey
from goulash.application.comments import (
    CommentKeyConflict,
    CommentRateExceeded,
    SupplierNotFound,
    create_comment,
    get_comments,
)
from goulash.application.session import BrowserSession
from goulash.infrastructure.postgres.comments import PostgresCommentStore

class CommentRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        handler = super().get_route_handler()

        async def route(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError as exc:
                return validation_error_response(
                    exc.errors(), fallback_code="validation_error",
                    field_messages={"text": "Введите текст комментария."},
                )

        return route


router = APIRouter(tags=["community"], route_class=CommentRoute)


@router.get("/suppliers/{id}/comments")
def read_comments(id: UUID, db: DB) -> CommentsResponse:
    try:
        comments = get_comments(PostgresCommentStore(db), id)
    except SupplierNotFound:
        raise HTTPException(404, detail="supplier_not_found") from None
    return CommentsResponse(
        comments=[CommentResponse.model_validate(comment) for comment in comments], count=len(comments),
    )


@router.post(
    "/suppliers/{id}/comments", status_code=201, response_model=PostedCommentResponse,
    responses={200: {"model": PostedCommentResponse}, 422: {"model": CatalogError}, 429: {"model": CatalogError}},
)
def post_comment(
    id: UUID, body: CreateComment, request: Request, response: Response, db: DB,
    session: Annotated[BrowserSession, Depends(require_csrf)], idempotency_key: IdempotencyKey,
) -> PostedCommentResponse | JSONResponse:
    if session.buyer:
        actor = f"buyer:{session.buyer.id}"
        bucket = actor
    else:
        actor = f"guest:{session.anonymous_id}"
        bucket = f"client:{request.client.host if request.client else 'unknown'}"
    key = sha256(f"{actor}:{idempotency_key}".encode()).hexdigest()
    rate_actor = sha256(bucket.encode()).hexdigest()
    try:
        result = create_comment(PostgresCommentStore(db), id, key, body.text, rate_actor)
    except SupplierNotFound:
        raise HTTPException(404, detail="supplier_not_found") from None
    except CommentKeyConflict:
        raise HTTPException(409, detail="idempotency_key_conflict") from None
    except CommentRateExceeded as exc:
        error = CatalogError(error=ErrorDetails(code="rate_limited", message="Попробуйте позже."))
        return JSONResponse(
            status_code=429, content=error.model_dump(mode="json"),
            headers={**NO_STORE, "Retry-After": str(exc.retry_after)},
        )
    response.headers.update(NO_STORE)
    if not result.created:
        response.status_code = 200
    return PostedCommentResponse(comment=CommentResponse.model_validate(result.comment), count=result.count)
