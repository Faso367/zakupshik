"""The HTTP contract for purchase drafts and their public lookups."""

import re
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, PlainSerializer, StringConstraints
from pydantic_core import PydanticCustomError

from goulash.application.purchase import Destination, Draft, ItemInput, OrderStatus, UnitDimension


def _quantity_positive(value: str) -> str:
    if Decimal(value) <= 0:
        raise PydanticCustomError("positive_required", "quantity must be positive")
    return value


def _decimal_text(value: Decimal) -> str:
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _calendar_date(value: object) -> object:
    if not isinstance(value, str) or re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value) is None:
        raise ValueError("expected a calendar date in YYYY-MM-DD format")
    return value


QuantityInput = Annotated[
    str,
    StringConstraints(strict=True, pattern=r"^[0-9]{1,12}(\.[0-9]{1,6})?$"),
    AfterValidator(_quantity_positive),
    Field(description="Positive decimal string with at most six fractional digits."),
]
DecimalOutput = Annotated[Decimal, PlainSerializer(_decimal_text, return_type=str)]
UnitCode = Annotated[str, StringConstraints(min_length=1, max_length=24, pattern=r"^[a-z][a-z0-9_]*$")]
Revision = Annotated[int, Field(strict=True, ge=1, le=9_223_372_036_854_775_807)]
CalendarDate = Annotated[date, BeforeValidator(_calendar_date)]
RequestKey = Annotated[str, Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9._:-]+$")]


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class _Output(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class DestinationInput(_Input):
    territory_code: Annotated[str, Field(min_length=1, max_length=80, pattern=r"^[^\x00]+$")] | None = None
    address: Annotated[str, Field(min_length=1, max_length=500, pattern=r"^[^\x00]+$")] | None = None


class PurchaseItemCreate(_Input):
    category_id: UUID
    product_id: UUID | None = None
    description: Annotated[str, Field(min_length=1, max_length=500, pattern=r"^[^\x00]+$")] | None = None
    quantity: QuantityInput
    unit: UnitCode

    def to_item(self, item_id: UUID | None = None) -> ItemInput:
        return ItemInput(item_id, self.category_id, self.product_id, self.description, Decimal(self.quantity), self.unit)


class PurchaseItemUpdate(PurchaseItemCreate):
    id: UUID | None = Field(default=None, description="ID of an existing row in this order. Omit for a new row.")


class _DraftInput(_Input):
    destination: DestinationInput
    needed_by: CalendarDate | None = None

    def _to_draft(self, items: tuple[ItemInput, ...]) -> Draft:
        return Draft(Destination(**self.destination.model_dump()), self.needed_by, items)


class PurchaseOrderCreate(_DraftInput):
    request_key: RequestKey
    items: list[PurchaseItemCreate] = Field(max_length=100)

    def to_draft(self) -> Draft:
        return self._to_draft(tuple(item.to_item() for item in self.items))


class PurchaseOrderUpdate(_DraftInput):
    revision: Revision
    items: list[PurchaseItemUpdate] = Field(max_length=100)

    def to_draft(self) -> Draft:
        return self._to_draft(tuple(item.to_item(item.id) for item in self.items))


class DestinationResponse(_Output):
    territory_code: str | None
    address: str | None


class PurchaseOrderItem(_Output):
    id: UUID
    category_id: UUID
    product_id: UUID | None
    description: str | None
    quantity: DecimalOutput
    unit: str
    needs_reselection: bool


class PurchaseOrderSummary(_Output):
    id: UUID
    status: OrderStatus
    revision: int
    created_at: datetime
    updated_at: datetime
    needed_by: date | None
    item_count: int


class PurchaseOrder(PurchaseOrderSummary):
    destination: DestinationResponse
    items: list[PurchaseOrderItem]


class PurchaseOrderList(BaseModel):
    items: list[PurchaseOrderSummary]
    offset: int
    limit: int
    has_more: bool


class PurchaseItemSuggestionResponse(_Output):
    kind: Literal["category", "product"]
    category_id: UUID
    product_id: UUID | None
    label: str
    category_name: str
    supplier_name: str | None = Field(description="Published supplier name for a product, or null for a category.")


class PurchaseItemSuggestions(BaseModel):
    items: list[PurchaseItemSuggestionResponse]


class PurchaseUnitResponse(_Output):
    code: str
    label: str
    dimension: UnitDimension
    decimal_places: int
    base_unit: str | None
    scale_to_base: DecimalOutput | None


class PurchaseUnits(BaseModel):
    items: list[PurchaseUnitResponse]
