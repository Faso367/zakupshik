from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from goulash.api.routers.catalog import CatalogRoute, CatalogService
from goulash.api.routers.negotiations import router as negotiations_router
from goulash.api.routers.session import DB, NO_STORE, BuyerRequired, require_buyer_csrf
from goulash.api.schemas.catalog import CatalogQuery
from goulash.api.schemas.selection import SelectionResponse
from goulash.application.selection import OfferNotFound, read_selection, select_offer, unselect_offer
from goulash.application.session import Buyer
from goulash.infrastructure.postgres.selection import PostgresSelectionStore

router = APIRouter(tags=["selection"], route_class=CatalogRoute)
SelectionQuery = Annotated[CatalogQuery, Query()]
WritingBuyer = Annotated[Buyer, Depends(require_buyer_csrf)]


@router.get("/me/selection")
def get_selection(
    query: SelectionQuery, service: CatalogService, buyer: BuyerRequired, db: DB, response: Response,
) -> SelectionResponse:
    view = read_selection(PostgresSelectionStore(db), service, buyer.id, query.to_filters(service))
    response.headers.update(NO_STORE)
    return SelectionResponse.from_view(view)


@router.get("/me/selection/compare")
def compare_selection(
    query: SelectionQuery, service: CatalogService, buyer: BuyerRequired, db: DB, response: Response,
) -> SelectionResponse:
    view = read_selection(PostgresSelectionStore(db), service, buyer.id, query.to_filters(service), compare=True)
    response.headers.update(NO_STORE)
    return SelectionResponse.from_view(view)


@router.put("/me/selection/items/{offer_id}")
def put_selection_item(
    offer_id: UUID, query: SelectionQuery, service: CatalogService, buyer: WritingBuyer, db: DB, response: Response,
) -> SelectionResponse:
    filters = query.to_filters(service)
    store = PostgresSelectionStore(db)
    try:
        select_offer(store, buyer.id, offer_id)
    except OfferNotFound:
        raise HTTPException(404, detail="offer_not_found", headers=NO_STORE) from None
    response.headers.update(NO_STORE)
    return SelectionResponse.from_view(read_selection(store, service, buyer.id, filters))


@router.delete("/me/selection/items/{offer_id}")
def delete_selection_item(
    offer_id: UUID, query: SelectionQuery, service: CatalogService, buyer: WritingBuyer, db: DB, response: Response,
) -> SelectionResponse:
    filters = query.to_filters(service)
    store = PostgresSelectionStore(db)
    unselect_offer(store, buyer.id, offer_id)
    response.headers.update(NO_STORE)
    return SelectionResponse.from_view(read_selection(store, service, buyer.id, filters))


router.include_router(negotiations_router)
