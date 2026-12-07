"""Validate a chosen estimate and value receipts against the frozen plan."""

import json
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal, localcontext
from hashlib import sha256
from uuid import UUID

from pydantic import BaseModel

from goulash.api.purchase_calculation import PURCHASE_ZONE, snapshot_view
from goulash.api.schemas.purchase import DestinationResponse
from goulash.api.schemas.purchase_calculation import PurchaseMoney, PurchaseVariant
from goulash.api.schemas.purchase_lifecycle import (
    ConfirmPurchaseOrder,
    PurchaseDeal,
    PurchaseDealAllocation,
    PurchaseDealShipment,
    ReceivePurchaseOrder,
)
from goulash.application.purchase import DraftErrors, Order
from goulash.application.purchase_candidates import PurchaseCandidates, purchase_offer_fingerprints
from goulash.domain.offers import PriceKind
from goulash.domain.purchase_cost import convert, price_cost
from goulash.domain.purchase_types import PACKAGE_UNITS, Package, Price, Quantity, Status, Vat
from goulash.infrastructure.postgres.purchase_models import PurchaseCalculationRow, PurchaseConfirmationRow
from goulash.infrastructure.postgres.purchase_store import CalculationStale


class ConfirmationConflict(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message


def request_fingerprint(resource_id: UUID, body: BaseModel) -> bytes:
    data = [str(resource_id), body.model_dump(mode="json", exclude={"request_key"})]
    return sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).digest()


def confirm_variant(
    order: Order, snapshot: PurchaseCalculationRow, body: ConfirmPurchaseOrder, now: datetime,
    load_candidates: Callable[[set[UUID]], PurchaseCandidates],
) -> dict:
    estimate = snapshot_view(snapshot)
    variant = next((variant for variant in estimate.variants if variant.id == body.variant_id), None)
    if variant is None:
        raise DraftErrors([("variant_id", "variant_unknown")])
    if variant.status != Status.COMPLETE or variant.total is None:
        raise ConfirmationConflict("purchase_variant_incomplete", "Уточните недостающие условия для выбранного варианта.")
    if variant.surplus and not body.accept_surplus:
        raise ConfirmationConflict("purchase_surplus_confirmation_required", "Подтвердите покупку с запасом.")
    today = now.astimezone(PURCHASE_ZONE).date()
    if order.needed_by is not None and order.needed_by < today:
        raise ConfirmationConflict("purchase_deadline_expired", "Укажите новый срок поставки и пересчитайте смету.")
    if any(shipment.arrives_by is not None and shipment.arrives_by < today for shipment in variant.shipments):
        raise ConfirmationConflict("purchase_shipment_date_expired", "Уточните дату отгрузки у поставщика и пересчитайте смету.")

    offer_ids = {line.offer_id for line in variant.allocations}
    fingerprints = snapshot.payload.get("offer_fingerprints", {})
    expected = {str(offer_id): fingerprints.get(str(offer_id)) for offer_id in offer_ids}
    candidates = load_candidates(offer_ids)
    if purchase_offer_fingerprints(candidates, offer_ids) != expected:
        raise CalculationStale
    if estimate.calculated_at.astimezone(PURCHASE_ZONE).date() != today and any(
        option.lead_time is not None and option.lead_time.starts_at == "calculation"
        for rows in candidates.candidates_by_item.values() for offer in rows for option in offer.deliveries
    ):
        # A relative lead time must be measured from the new date.
        raise CalculationStale
    return variant.model_dump(mode="json")


def _validate_entries(
    expected: set[UUID], submitted: list[UUID], field: str, id_field: str,
) -> list[tuple[str, str]]:
    seen: set[UUID] = set()
    errors = []
    for index, value in enumerate(submitted):
        if value in seen:
            errors.append((f"{field}.{index}.{id_field}", "duplicate_receipt_entry"))
        elif value not in expected:
            errors.append((f"{field}.{index}.{id_field}", "unknown_receipt_entry"))
        seen.add(value)
    if expected - seen:
        errors.append((field, "missing_receipt_entries"))
    return errors


def record_deal(
    id: UUID, order_id: UUID, destination: DestinationResponse, confirmation: PurchaseConfirmationRow,
    body: ReceivePurchaseOrder, today: date,
) -> dict:
    plan = PurchaseVariant.model_validate(confirmation.variant)
    errors = _validate_entries(
        {line.id for line in plan.allocations}, [line.allocation_id for line in body.allocations],
        "allocations", "allocation_id",
    )
    errors.extend(_validate_entries(
        {shipment.id for shipment in plan.shipments}, [shipment.shipment_id for shipment in body.shipments],
        "shipments", "shipment_id",
    ))
    if body.received_on > today:
        errors.append(("received_on", "receipt_date_in_future"))
    if errors:
        raise DraftErrors(errors)

    actuals = {line.allocation_id: (index, line) for index, line in enumerate(body.allocations)}
    freight = {shipment.shipment_id: shipment for shipment in body.shipments}
    allocations = []
    with localcontext(prec=80):
        for planned in plan.allocations:
            index, actual = actuals[planned.id]
            quantity, unit_price = Decimal(actual.quantity), Decimal(actual.unit_price)
            if planned.unit in (PACKAGE_UNITS | {"piece"}) and quantity != quantity.to_integral_value():
                errors.append((f"allocations.{index}.quantity", "receipt_whole_quantity_required"))
                continue
            price_unit = planned.unit_price.unit
            packages = tuple(Package(p.unit, Quantity(p.content.value, p.content.unit)) for p in planned.packages)
            count = convert(Quantity(quantity, planned.unit), price_unit, packages) if price_unit else None
            if count is None:
                # The selected variant can only be complete with a compatible price unit.
                raise ValueError("Frozen purchase allocation lacks a compatible price unit")
            gross_price = Price(kind=PriceKind.FIXED, amount=unit_price, unit=price_unit, currency="RUB", vat=Vat.INCLUDED)
            cost, _ = price_cost(gross_price, count)
            allocations.append(PurchaseDealAllocation(
                allocation_id=planned.id, labels=planned.labels, quantity=quantity, unit=planned.unit,
                unit_price=unit_price, price_unit=price_unit, line_total=PurchaseMoney(amount=cost.amount),
            ))
        if errors:
            raise DraftErrors(errors)
        shipments = [
            PurchaseDealShipment(
                shipment_id=planned.id, supplier_name=planned.supplier_name, warehouse=planned.warehouse,
                cost=PurchaseMoney(amount=Decimal(freight[planned.id].cost)),
            )
            for planned in plan.shipments
        ]
        total = sum((line.line_total.amount for line in allocations), Decimal(0))
        total += sum((shipment.cost.amount for shipment in shipments), Decimal(0))
    return PurchaseDeal(
        id=id, order_id=order_id, received_on=body.received_on, confirmed_at=confirmation.confirmed_at,
        destination=destination, allocations=allocations, shipments=shipments, total=PurchaseMoney(amount=total),
    ).model_dump(mode="json")
