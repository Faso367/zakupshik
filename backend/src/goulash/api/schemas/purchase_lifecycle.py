"""HTTP contract for frozen purchase plans, receipts and deal history."""

from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from pydantic import Field, StrictBool

from goulash.api.schemas.purchase import CalendarDate, DecimalOutput, DestinationResponse, RequestKey, Revision, _Input, _Output
from goulash.api.schemas.purchase_calculation import NonnegativeAmount, PurchaseMoney, PurchaseOfferLabels, PurchaseVariant

GrossUnitPrice = Annotated[str, Field(strict=True, pattern=r"^[0-9]{1,13}(\.[0-9]{1,14})?$")]
FreightCost = Annotated[str, Field(strict=True, pattern=r"^[0-9]{1,30}(\.[0-9]{1,2})?$")]


class ConfirmPurchaseOrder(_Input):
    revision: Revision
    request_key: RequestKey
    calculation_id: UUID
    variant_id: UUID
    accept_surplus: StrictBool


class PurchaseConfirmation(_Output):
    calculation_id: UUID
    confirmed_at: datetime
    variant: PurchaseVariant
    deal_id: UUID | None = Field(default=None, description="Set once the order has been received.")


class ReceivedPurchaseAllocation(_Input):
    allocation_id: UUID
    quantity: NonnegativeAmount = Field(description="Actual quantity in the frozen allocation unit. Zero records a shortfall.")
    unit_price: GrossUnitPrice = Field(description="RUB including applicable VAT per original price unit in the frozen allocation.")


class ReceivedPurchaseShipment(_Input):
    shipment_id: UUID
    cost: FreightCost = Field(description="Actual RUB including applicable VAT for the whole shipment, to the kopeck.")


class ReceivePurchaseOrder(_Input):
    revision: Revision
    request_key: RequestKey
    received_on: CalendarDate
    allocations: list[ReceivedPurchaseAllocation]
    shipments: list[ReceivedPurchaseShipment]


class PurchaseDealAllocation(_Output):
    allocation_id: UUID
    labels: PurchaseOfferLabels
    quantity: DecimalOutput
    unit: str
    unit_price: DecimalOutput
    price_unit: str
    line_total: PurchaseMoney


class PurchaseDealShipment(_Output):
    shipment_id: UUID
    supplier_name: str
    warehouse: str | None
    cost: PurchaseMoney


class PurchaseDeal(_Output):
    id: UUID
    order_id: UUID
    received_on: date
    confirmed_at: datetime
    destination: DestinationResponse
    allocations: list[PurchaseDealAllocation]
    shipments: list[PurchaseDealShipment]
    total: PurchaseMoney


class PurchaseDealList(_Output):
    items: list[PurchaseDeal]
    offset: int
    limit: int
    has_more: bool


class RepeatPurchaseDeal(_Input):
    request_key: RequestKey
