import json
from hashlib import sha256
from typing import Annotated

from fastapi import APIRouter, Depends, Response
from fastapi.responses import JSONResponse

from goulash.api.routers.catalog import CatalogRoute
from goulash.api.routers.comments import router as comments_router
from goulash.api.routers.session import DB, NO_STORE, require_buyer_csrf
from goulash.api.schemas.catalog import (
    CatalogError,
    CategoryResponse,
    ErrorDetails,
    ErrorField,
    OfferResponse,
    ProductResponse,
    SupplierResponse,
)
from goulash.api.schemas.community import CandidateResponse, CreateCandidate, CreateCategory, IdempotencyKey
from goulash.application.community import (
    CandidateKeyConflict,
    CategoryExists,
    CategoryNotFound,
    DeliveryTerritoryNotFound,
    create_candidate,
    create_category,
    read_candidate_offer,
)
from goulash.application.session import Buyer
from goulash.infrastructure.postgres.community import PostgresCommunityStore
from goulash.infrastructure.postgres.selection import selected_offer_ids

router = APIRouter(tags=["community"], route_class=CatalogRoute)
WritingBuyer = Annotated[Buyer, Depends(require_buyer_csrf)]


def _error(
    status: int, code: str, message: str, *, field: str | None = None, field_code: str | None = None,
) -> JSONResponse:
    fields = [ErrorField(field=field, code=field_code or code)] if field else None
    error = CatalogError(error=ErrorDetails(code=code, message=message, fields=fields))
    return JSONResponse(status_code=status, content=error.model_dump(mode="json"), headers=NO_STORE)


@router.post("/categories", status_code=201, response_model=CategoryResponse, responses={409: {"model": CatalogError}})
def post_category(body: CreateCategory, response: Response, db: DB, buyer: WritingBuyer) -> CategoryResponse | JSONResponse:
    try:
        category = create_category(PostgresCommunityStore(db), body.name, buyer)
    except CategoryExists:
        return _error(409, "category_exists", "Такая категория уже есть.", field="name")
    response.headers.update(NO_STORE)
    return CategoryResponse.model_validate(category)


@router.post(
    "/candidates", status_code=201, response_model=CandidateResponse,
    responses={200: {"model": CandidateResponse}, 409: {"model": CatalogError}},
)
def post_candidate(
    body: CreateCandidate, response: Response, db: DB,
    buyer: WritingBuyer, idempotency_key: IdempotencyKey,
) -> CandidateResponse | JSONResponse:
    payload = json.dumps(body.model_dump(mode="json"), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    request_digest = sha256(payload.encode()).hexdigest()
    store = PostgresCommunityStore(db)
    try:
        result = create_candidate(store, body.draft(), buyer.id, idempotency_key, request_digest)
    except CategoryNotFound:
        return _error(404, "category_not_found", "Категория не найдена.", field="category_id")
    except DeliveryTerritoryNotFound:
        return _error(
            422, "validation_error", "Территория доставки не найдена.",
            field="territory_codes", field_code="unknown_territory",
        )
    except CandidateKeyConflict:
        return _error(409, "idempotency_key_conflict", "Этот ключ уже использован для другой записи.")
    selected = selected_offer_ids(db, buyer.id, {result.offer_id})
    item = read_candidate_offer(store, result, selected=result.offer_id in selected)
    response.headers.update(NO_STORE)
    if not result.created:
        response.status_code = 200
    return CandidateResponse(
        supplier=SupplierResponse.model_validate(item.row.supplier),
        product=ProductResponse.model_validate(item.row.product),
        offer=OfferResponse.from_evaluated(item),
        selected=item.selected is True,
    )


router.include_router(comments_router)
