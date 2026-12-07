"""Order endpoints for the current buyer and public purchase lookups."""

from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from http import HTTPStatus
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import StringConstraints
from sqlalchemy.orm import Session

from goulash.api.errors import NO_STORE, validation_error_response
from goulash.api.purchase_calculation import PURCHASE_ZONE, domain_order, make_quote, make_snapshot, read_quotes, snapshot_view
from goulash.api.purchase_lifecycle import ConfirmationConflict, confirm_variant, record_deal, request_fingerprint
from goulash.api.routers.session import DB, BuyerRequired, require_buyer_csrf
from goulash.api.schemas.catalog import CatalogError, ErrorDetails
from goulash.api.schemas.purchase import (
    DestinationResponse,
    PurchaseItemSuggestionResponse,
    PurchaseItemSuggestions,
    PurchaseOrder,
    PurchaseOrderCreate,
    PurchaseOrderList,
    PurchaseOrderSummary,
    PurchaseOrderUpdate,
    PurchaseUnitResponse,
    PurchaseUnits,
)
from goulash.api.schemas.purchase_calculation import CalculatePurchaseOrder, PurchaseCalculation, PurchaseQuoteInput
from goulash.api.schemas.purchase_lifecycle import (
    ConfirmPurchaseOrder,
    PurchaseConfirmation,
    PurchaseDeal,
    PurchaseDealList,
    ReceivePurchaseOrder,
    RepeatPurchaseDeal,
)
from goulash.application.purchase import (
    DraftErrors,
    OrderNotFound,
    OrderStatus,
    RequestKeyConflict,
    RevisionConflict,
    StatusConflict,
)
from goulash.application.purchase_candidates import PurchaseCandidates, load_purchase_candidates
from goulash.application.session import Buyer
from goulash.domain.purchase_types import Order as CalculationOrder
from goulash.infrastructure.postgres.catalog_read import PostgresCatalogReader
from goulash.infrastructure.postgres.purchase_catalog import PostgresPurchaseCatalog
from goulash.infrastructure.postgres.purchase_store import CalculationNotFound, CalculationStale, PostgresPurchaseStore


class PurchaseRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        handler = super().get_route_handler()

        async def route(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError as exc:
                fields = []
                for error in exc.errors():
                    location = error.get("loc", ())[1:]
                    if error.get("type") == "json_invalid":
                        location = ()
                    field = ".".join(map(str, location)) or "request"
                    fields.append({"loc": (field,), "type": error.get("type", "invalid")})
                return validation_error_response(fields)
            except DraftErrors as exc:
                return validation_error_response([{"loc": (field,), "type": code} for field, code in exc.fields])
            except (OrderNotFound, CalculationNotFound):
                raise HTTPException(HTTPStatus.NOT_FOUND) from None
            except RequestKeyConflict:
                raise HTTPException(HTTPStatus.CONFLICT, detail="idempotency_key_conflict") from None
            except RevisionConflict:
                return _conflict("order_revision_conflict", "Заказ уже изменился. Откройте актуальную версию.")
            except CalculationStale:
                return _conflict("calculation_stale", "Рассчитайте актуальную смету.")
            except ConfirmationConflict as exc:
                return _conflict(exc.code, exc.message)
            except StatusConflict:
                return _conflict("order_status_conflict", "Действие недоступно в текущем статусе заказа.")

        return route


router = APIRouter(tags=["purchase"], route_class=PurchaseRoute)
WritingBuyer = Annotated[Buyer, Depends(require_buyer_csrf)]
ORDER_PATH = "/me/purchase-orders"
DEAL_PATH = "/me/purchase-deals"
NO_STORE_RESPONSE = {"headers": {"Cache-Control": {"schema": {"type": "string", "enum": [NO_STORE]}}}}
AUTH = {401: {"model": CatalogError, "description": "buyer_required"}}
CSRF = {403: {"model": CatalogError, "description": "invalid_csrf"}}
NOT_FOUND = {404: {"model": CatalogError, "description": "Order not found"}}
CALCULATION_CONFLICT = {
    409: {"model": CatalogError, "description": "order_revision_conflict, calculation_stale or order_status_conflict"},
}
ORDER_RESOURCE = f"{ORDER_PATH}/{{id}}"
QUOTE_RESOURCE = f"{ORDER_RESOURCE}/quotes/{{target_id}}"
DEAL_RESOURCE = f"{DEAL_PATH}/{{id}}"
IDEMPOTENCY_CONFLICT = {409: {"model": CatalogError, "description": "idempotency_key_conflict"}}
TRANSITION_CONFLICTS = "order_revision_conflict, order_status_conflict or idempotency_key_conflict"


def _store(db: DB) -> PostgresPurchaseStore:
    return PostgresPurchaseStore(db)


Store = Annotated[PostgresPurchaseStore, Depends(_store)]


def _conflict(code: str, message: str) -> JSONResponse:
    error = CatalogError(error=ErrorDetails(code=code, message=message))
    return JSONResponse(status_code=409, content=error.model_dump(mode="json"))


def _load_candidates(db: Session, order: CalculationOrder, *, offer_ids: set[UUID] | None = None) -> PurchaseCandidates:
    code = order.destination.territory_code
    territory = PostgresCatalogReader(db).territory(code) if code is not None else None
    return load_purchase_candidates(PostgresPurchaseCatalog(db, offer_ids=offer_ids), order, territory=territory)


@router.get("/purchase-items", operation_id="list_purchase_items", responses={200: NO_STORE_RESPONSE})
def list_purchase_items(
    db: DB,
    q: Annotated[str, StringConstraints(strip_whitespace=True), Query(min_length=1, max_length=80, pattern=r"^[^\x00]+$")],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> PurchaseItemSuggestions:
    suggestions = PostgresPurchaseCatalog(db).suggest_items(q, limit=limit)
    return PurchaseItemSuggestions(
        items=[PurchaseItemSuggestionResponse.model_validate(item) for item in suggestions],
    )


@router.get("/purchase-units", operation_id="list_purchase_units")
def list_units(
    store: Store,
    q: Annotated[str, Query(max_length=80, pattern=r"^[^\x00]*$")] = "",
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> PurchaseUnits:
    return PurchaseUnits(items=[PurchaseUnitResponse.model_validate(unit) for unit in store.list_units(q, limit)])


@router.get(ORDER_PATH, operation_id="list_purchase_orders", responses={200: NO_STORE_RESPONSE, **AUTH})
def list_orders(
    buyer: BuyerRequired,
    store: Store,
    status: OrderStatus | None = None,
    offset: Annotated[int, Query(ge=0, le=2_147_483_647)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> PurchaseOrderList:
    rows = store.list_orders(buyer.id, status, offset, limit + 1)
    return PurchaseOrderList(
        items=[PurchaseOrderSummary.model_validate(row) for row in rows[:limit]],
        offset=offset, limit=limit, has_more=len(rows) > limit,
    )


@router.post(
    ORDER_PATH, operation_id="create_purchase_order", status_code=201, response_model=PurchaseOrder,
    description="Save a draft. A replay of the same request returns the current state of the same order.",
    responses={201: NO_STORE_RESPONSE, **AUTH, **CSRF, **IDEMPOTENCY_CONFLICT},
)
def create_order(body: PurchaseOrderCreate, buyer: WritingBuyer, store: Store) -> PurchaseOrder:
    return PurchaseOrder.model_validate(store.create(buyer.id, body.request_key, body.to_draft()))


@router.get(f"{ORDER_PATH}/{{id}}", operation_id="get_purchase_order", responses={200: NO_STORE_RESPONSE, **AUTH, **NOT_FOUND})
def get_order(id: UUID, buyer: BuyerRequired, store: Store) -> PurchaseOrder:
    return PurchaseOrder.model_validate(store.get(buyer.id, id))


@router.put(
    f"{ORDER_PATH}/{{id}}", operation_id="update_purchase_order", response_model=PurchaseOrder,
    description="Replace the draft at the specified revision. Omitted rows are removed.",
    responses={200: NO_STORE_RESPONSE, **AUTH, **CSRF, **NOT_FOUND,
               409: {"model": CatalogError, "description": "order_revision_conflict or order_status_conflict"}},
)
def update_order(id: UUID, body: PurchaseOrderUpdate, buyer: WritingBuyer, store: Store) -> PurchaseOrder:
    return PurchaseOrder.model_validate(store.update(buyer.id, id, body.revision, body.to_draft()))


@router.post(
    f"{ORDER_RESOURCE}/calculate", operation_id="calculate_purchase_order",
    description="Calculate and save the latest estimate for the specified draft revision.",
    responses={200: NO_STORE_RESPONSE, **AUTH, **CSRF, **NOT_FOUND, **CALCULATION_CONFLICT},
)
def calculate_order(id: UUID, body: CalculatePurchaseOrder, buyer: WritingBuyer, store: Store) -> PurchaseCalculation:
    draft, previous, saved_quotes = store.calculation_inputs(buyer.id, id, body.revision)
    order = domain_order(draft)
    db = store.db
    candidates = _load_candidates(db, order)
    quotes = read_quotes(saved_quotes, order)
    saved_target_ids = {row.target_id for row in saved_quotes}
    # Release the read transaction and its connection while the optimizer runs.
    db.rollback()
    view, snapshot = make_snapshot(order, body.revision, candidates, datetime.now(timezone.utc), quotes, saved_target_ids)
    store.save_calculation(buyer.id, snapshot, replaces=previous)
    return view


@router.get(
    f"{ORDER_RESOURCE}/calculation", operation_id="get_purchase_calculation",
    description="Read the latest estimate, without recalculating it.",
    responses={
        200: NO_STORE_RESPONSE, **AUTH,
        404: {"model": CatalogError, "description": "Order or saved calculation not found"},
        409: {"model": CatalogError, "description": "calculation_stale"},
    },
)
def get_calculation(id: UUID, buyer: BuyerRequired, store: Store) -> PurchaseCalculation:
    return snapshot_view(store.get_calculation(buyer.id, id))


@router.put(
    QUOTE_RESOURCE, operation_id="put_purchase_quote",
    description="Replace the answer for a target in the current calculation. Returns a new order revision.",
    responses={200: NO_STORE_RESPONSE, **AUTH, **CSRF, **NOT_FOUND, **CALCULATION_CONFLICT},
)
def put_quote(id: UUID, target_id: UUID, body: PurchaseQuoteInput, buyer: WritingBuyer, store: Store) -> PurchaseOrder:
    try:
        snapshot = store.get_calculation(buyer.id, id, expected_revision=body.revision)
    except CalculationNotFound:
        raise CalculationStale from None
    quote = make_quote(snapshot, target_id, body, datetime.now(timezone.utc))
    return PurchaseOrder.model_validate(store.save_quote(buyer.id, body.revision, quote))


@router.delete(
    QUOTE_RESOURCE, operation_id="delete_purchase_quote",
    description="Remove a saved answer at the current order revision, including answers that no longer apply.",
    responses={
        200: NO_STORE_RESPONSE, **AUTH, **CSRF, **CALCULATION_CONFLICT,
        404: {"model": CatalogError, "description": "Order or saved answer not found"},
    },
)
def delete_quote(
    id: UUID, target_id: UUID, revision: Annotated[int, Query(ge=1, le=9_223_372_036_854_775_807)],
    buyer: WritingBuyer, store: Store,
) -> PurchaseOrder:
    return PurchaseOrder.model_validate(store.delete_quote(buyer.id, id, revision, target_id, datetime.now(timezone.utc)))


@router.post(
    f"{ORDER_RESOURCE}/confirm", operation_id="confirm_purchase_order",
    description="Freeze a complete variant from the latest calculation. Replaying a successful request returns its original order revision.",
    responses={
        200: NO_STORE_RESPONSE, **AUTH, **CSRF, **NOT_FOUND,
        409: {"model": CatalogError, "description": (
            f"{TRANSITION_CONFLICTS}, calculation_stale, purchase_variant_incomplete, "
            "purchase_surplus_confirmation_required, purchase_deadline_expired or purchase_shipment_date_expired"
        )},
    },
)
def confirm_order(id: UUID, body: ConfirmPurchaseOrder, buyer: WritingBuyer, store: Store) -> PurchaseOrder:
    now = datetime.now(timezone.utc)
    result = store.confirm(
        buyer.id, id, body.revision, body.request_key, request_fingerprint(id, body), body.calculation_id, now,
        lambda order, snapshot: confirm_variant(
            order, snapshot, body, now, lambda offer_ids: _load_candidates(store.db, domain_order(order), offer_ids=offer_ids),
        ),
    )
    return PurchaseOrder.model_validate(result)


@router.get(
    f"{ORDER_RESOURCE}/confirmation", operation_id="get_purchase_confirmation",
    description="Read the frozen plan and, after reception, the ID of the saved deal.",
    responses={200: NO_STORE_RESPONSE, **AUTH, **NOT_FOUND},
)
def get_confirmation(id: UUID, buyer: BuyerRequired, store: Store) -> PurchaseConfirmation:
    confirmation, deal_id = store.get_confirmation(buyer.id, id)
    return PurchaseConfirmation(
        calculation_id=confirmation.calculation_id, confirmed_at=confirmation.confirmed_at,
        variant=confirmation.variant, deal_id=deal_id,
    )


@router.post(
    f"{ORDER_RESOURCE}/receive", operation_id="receive_purchase_order",
    description="Record one actual receipt. Supply every frozen allocation and shipment exactly once.",
    responses={
        200: NO_STORE_RESPONSE, **AUTH, **CSRF, **NOT_FOUND,
        409: {"model": CatalogError, "description": TRANSITION_CONFLICTS},
    },
)
def receive_order(id: UUID, body: ReceivePurchaseOrder, buyer: WritingBuyer, store: Store) -> PurchaseDeal:
    now = datetime.now(timezone.utc)
    payload = store.receive(
        buyer.id, id, body.revision, body.request_key, request_fingerprint(id, body), body.received_on, now,
        lambda deal_id, row, confirmation: record_deal(
            deal_id, id, DestinationResponse(territory_code=row.territory_code, address=row.address),
            confirmation, body, now.astimezone(PURCHASE_ZONE).date(),
        ),
    )
    return PurchaseDeal.model_validate(payload)


@router.get(DEAL_PATH, operation_id="list_purchase_deals", responses={200: NO_STORE_RESPONSE, **AUTH})
def list_deals(
    buyer: BuyerRequired, store: Store,
    offset: Annotated[int, Query(ge=0, le=2_147_483_647)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> PurchaseDealList:
    deals = store.list_deals(buyer.id, offset, limit + 1)
    return PurchaseDealList(
        items=[PurchaseDeal.model_validate(row.payload) for row in deals[:limit]],
        offset=offset, limit=limit, has_more=len(deals) > limit,
    )


@router.get(DEAL_RESOURCE, operation_id="get_purchase_deal", responses={200: NO_STORE_RESPONSE, **AUTH, **NOT_FOUND})
def get_deal(id: UUID, buyer: BuyerRequired, store: Store) -> PurchaseDeal:
    return PurchaseDeal.model_validate(store.get_deal(buyer.id, id).payload)


@router.post(
    f"{DEAL_RESOURCE}/repeat", operation_id="repeat_purchase_deal", status_code=201,
    description="Copy the deal's original demand and destination into a new draft with the delivery deadline unset.",
    responses={201: NO_STORE_RESPONSE, **AUTH, **CSRF, **NOT_FOUND, **IDEMPOTENCY_CONFLICT},
)
def repeat_deal(id: UUID, body: RepeatPurchaseDeal, buyer: WritingBuyer, store: Store) -> PurchaseOrder:
    draft = store.repeat(buyer.id, id, body.request_key, request_fingerprint(id, body))
    return PurchaseOrder.model_validate(draft)
