"""Public catalog HTTP entry points."""

import logging
from collections.abc import Awaitable, Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.routing import APIRoute
from pydantic import StringConstraints
from sqlalchemy.exc import DBAPIError, TimeoutError
from sqlalchemy.orm import Session

from goulash.api.dependencies import get_db
from goulash.api.errors import VALIDATION_MESSAGE, validation_error_response
from goulash.api.routers.session import optional_buyer
from goulash.api.schemas.catalog import (
    CatalogError,
    CategoriesResponse,
    ErrorDetails,
    ErrorField,
    OfferContext,
    SearchItem,
    SearchQuery,
    SearchResponse,
    SupplierCardResponse,
    TerritoriesResponse,
)
from goulash.application.catalog import Catalog, SupplierNotFound, UnknownTerritory
from goulash.application.session import Buyer
from goulash.infrastructure.postgres.catalog_read import PostgresCatalogReader
from goulash.infrastructure.postgres.selection import selected_offer_ids

logger = logging.getLogger(__name__)
NO_STORE = {"Cache-Control": "no-store"}
UNAVAILABLE_MESSAGE = "Не удалось прочитать каталог. Повторите запрос."
NOT_FOUND_MESSAGE = "Карточка поставщика не найдена."


def _error(
    status: int, code: str, message: str, fields: list[ErrorField] | None = None,
) -> JSONResponse:
    error = CatalogError(error=ErrorDetails(code=code, message=message, fields=fields))
    return JSONResponse(status_code=status, content=error.model_dump(mode="json"), headers=NO_STORE)


class CatalogRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        handler = super().get_route_handler()

        async def route(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError as exc:
                return validation_error_response(exc.errors())
            except UnknownTerritory as exc:
                return _error(
                    422, "validation_error", VALIDATION_MESSAGE,
                    [ErrorField(field=exc.field, code="unknown_territory")],
                )
            except SupplierNotFound:
                return _error(404, "supplier_not_found", NOT_FOUND_MESSAGE)
            except (DBAPIError, TimeoutError) as exc:
                logger.warning("Catalog database read failed (%s)", type(exc).__name__)
                return _error(503, "catalog_unavailable", UNAVAILABLE_MESSAGE)

        return route


def _error_example(description: str, code: str, fields: list[dict] | None = None) -> dict:
    error = {"code": code, "message": description}
    if fields is not None:
        error["fields"] = fields
    return {
        "model": CatalogError,
        "description": description,
        "content": {"application/json": {"example": {"error": error}}},
    }


router = APIRouter(
    tags=["catalog"],
    route_class=CatalogRoute,
    responses={
        503: _error_example(UNAVAILABLE_MESSAGE, "catalog_unavailable"),
    },
)
VALIDATION = _error_example(
    VALIDATION_MESSAGE, "validation_error", [{"field": "quantity", "code": "nonnegative_required"}],
)

DB = Annotated[Session, Depends(get_db)]
OptionalBuyer = Annotated[Buyer | None, Depends(optional_buyer)]


def get_catalog(db: DB) -> Catalog:
    reader = PostgresCatalogReader(db)
    return Catalog(reader, reader)


CatalogService = Annotated[Catalog, Depends(get_catalog)]


@router.get(
    "/categories",
    response_model=CategoriesResponse,
    description=(
        "List categories, or pass q to resolve an exact category name or a pilot synonym. "
        "Send the returned id as category_id when searching for suppliers. "
        "Example: q=пшеничная мука resolves to Мука when that category exists."
    ),
    responses={
        200: {"content": {"application/json": {"example": {"items": [{
            "id": "10000000-0000-4000-8000-000000000001", "name": "Мука", "author": None,
        }]}}}},
        422: _error_example(VALIDATION_MESSAGE, "validation_error", [{"field": "q", "code": "string_too_short"}]),
    },
)
def categories(
    service: CatalogService,
    q: Annotated[
        str, StringConstraints(strip_whitespace=True), Query(min_length=1, max_length=80),
    ] | None = None,
) -> CategoriesResponse:
    return CategoriesResponse(items=service.categories(q))


@router.get(
    "/territories",
    response_model=TerritoriesResponse,
    description=(
        "Read territory codes and their parents from the current catalog. "
        "Use code as territory_code or work_area_code. Omit territory_code or send any for any territory."
    ),
    responses={200: {"content": {"application/json": {"example": {"items": [
        {"code": "ru", "name": "Россия", "kind": "country", "parent_code": None},
        {"code": "sverdlovsk-oblast", "name": "Свердловская область", "kind": "region", "parent_code": "ru"},
        {"code": "ekaterinburg", "name": "Екатеринбург", "kind": "city", "parent_code": "sverdlovsk-oblast"},
    ]}}}}},
)
def territories(service: CatalogService) -> TerritoriesResponse:
    return TerritoriesResponse(items=service.territories())


@router.get(
    "/suppliers",
    response_model=SearchResponse,
    responses={
        200: {
            "content": {"application/json": {"examples": {
                "empty": {"summary": "No matching offers", "value": {"items": []}},
            }}},
        },
        401: _error_example("Войдите, чтобы фильтровать по статусу общения.", "buyer_required"),
        422: VALIDATION,
    },
)
def search(
    query: Annotated[SearchQuery, Query()], service: CatalogService,
    buyer: OptionalBuyer, db: DB, response: Response,
) -> SearchResponse | JSONResponse:
    if buyer is None and query.contact_status is not None:
        return _error(401, "buyer_required", "Войдите, чтобы фильтровать по статусу общения.")
    response.headers.update(NO_STORE)
    items = service.search(
        query.to_filters(service), buyer_id=buyer.id if buyer else None,
        selected_ids=selected_offer_ids(db, buyer.id) if buyer else None,
    )
    return SearchResponse(items=tuple(SearchItem.from_evaluated(item) for item in items))


@router.get(
    "/suppliers/{id}",
    response_model=SupplierCardResponse,
    responses={
        308: {"description": "Moved to the surviving supplier UUID", "headers": {
            "Location": {"schema": {"type": "string"}},
        }},
        404: _error_example(NOT_FOUND_MESSAGE, "supplier_not_found"),
        422: VALIDATION,
    },
)
def supplier(
    id: UUID, query: Annotated[OfferContext, Query()], service: CatalogService,
    buyer: OptionalBuyer, db: DB, request: Request, response: Response,
) -> SupplierCardResponse | RedirectResponse:
    response.headers.update(NO_STORE)
    card = service.supplier(
        id, query.to_filters(service), buyer_id=buyer.id if buyer else None,
        selected_ids=selected_offer_ids(db, buyer.id) if buyer else None,
    )
    canonical_id = card.card.supplier.id
    if canonical_id != id:
        target = request.url_for("supplier", id=canonical_id).path
        if request.url.query:
            target += f"?{request.url.query}"
        return RedirectResponse(target, status_code=308, headers=NO_STORE)
    return SupplierCardResponse.from_card(card)
