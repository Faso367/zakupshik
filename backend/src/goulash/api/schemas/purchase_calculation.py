"""HTTP representations of a saved estimate and supplier answers."""

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, model_validator
from pydantic_core import PydanticCustomError

from goulash.api.schemas.purchase import CalendarDate, DecimalOutput, QuantityInput, Revision, _Input, _Output
from goulash.domain.eligibility import Eligibility
from goulash.domain.offers import PriceKind
from goulash.domain.purchase_types import Availability, Basis, Method, Reason, Status, Vat

PurchaseUnitCode = Literal["g", "kg", "t", "ml", "l", "piece", "bag", "pack", "box", "pallet"]
NonnegativeAmount = Annotated[str, Field(strict=True, pattern=r"^[0-9]{1,12}(\.[0-9]{1,6})?$")]
VatRate = Annotated[str, Field(strict=True, pattern=r"^([0-9]{1,2}(\.[0-9]{1,6})?|100(\.0{1,6})?)$")]


class CalculatePurchaseOrder(_Input):
    revision: Revision


class _QuotedAmount(_Input):
    amount: NonnegativeAmount
    currency: Literal["RUB"]
    vat: Vat
    vat_rate: VatRate | None = None

    @model_validator(mode="after")
    def validate_vat(self):
        if self.vat == Vat.EXCLUDED and self.vat_rate is None:
            raise PydanticCustomError("vat_rate_required", "Supply the VAT rate for a net amount")
        if self.vat in (Vat.UNKNOWN, Vat.EXEMPT) and self.vat_rate is not None:
            raise PydanticCustomError("vat_rate_incompatible", "This VAT status cannot specify a rate")
        return self


class ItemQuotePrice(_QuotedAmount):
    unit: PurchaseUnitCode


class ShipmentQuoteTariff(_QuotedAmount):
    unit: Literal["trip"]


class _QuoteInput(_Input):
    revision: Revision
    calculation_id: UUID
    answered_on: CalendarDate | None = None


class PurchaseItemQuoteInput(_QuoteInput):
    kind: Literal["item"]
    variant_id: UUID
    price: ItemQuotePrice | None = None
    availability_confirmed: Literal[True] | None = None

    @model_validator(mode="after")
    def require_answer(self):
        if self.price is None and self.availability_confirmed is None:
            raise PydanticCustomError("quote_empty", "Supply a price or confirm availability")
        return self


class PurchaseShipmentQuoteInput(_QuoteInput):
    kind: Literal["shipment"]
    variant_id: UUID
    tariff: ShipmentQuoteTariff | None = None
    arrives_by: CalendarDate | None = None
    coverage_confirmed: Literal[True] | None = None
    method: Literal["external"] | None = None

    @model_validator(mode="after")
    def require_answer(self):
        if all(value is None for value in (self.tariff, self.arrives_by, self.coverage_confirmed, self.method)):
            raise PydanticCustomError("quote_empty", "Supply a tariff, date, coverage, or method")
        return self


class QuotedContents(_Input):
    value: QuantityInput
    unit: Literal["g", "kg", "t", "ml", "l", "piece"]


class QuotedPackage(_Input):
    unit: Literal["bag", "pack", "box", "pallet"]
    content: QuotedContents


class PurchaseOfferQuoteInput(_QuoteInput):
    kind: Literal["offer"]
    sale_unit: PurchaseUnitCode
    sale_step: QuantityInput | None = None
    minimum: NonnegativeAmount | None = None
    stock: NonnegativeAmount | None = None
    packages: list[QuotedPackage] = Field(default_factory=list, max_length=4)


PurchaseQuoteInput = Annotated[
    PurchaseItemQuoteInput | PurchaseShipmentQuoteInput | PurchaseOfferQuoteInput, Field(discriminator="kind"),
]


class PurchaseQuantity(_Output):
    value: DecimalOutput
    unit: str


class PurchasePackage(_Output):
    unit: str
    content: PurchaseQuantity


class PurchaseMoney(_Output):
    amount: DecimalOutput
    currency: Literal["RUB"] = "RUB"


class PurchaseCost(_Output):
    amount: DecimalOutput | None
    lower: DecimalOutput | None
    upper: DecimalOutput | None
    estimate: DecimalOutput | None
    currency: Literal["RUB"] = "RUB"


class PurchasePrice(_Output):
    kind: PriceKind
    basis: Basis
    amount: DecimalOutput | None
    amount_to: DecimalOutput | None
    currency: str | None
    unit: str | None
    vat: Vat
    vat_rate: DecimalOutput | None
    evidence: str | None
    observed_on: date | None


class PurchaseOfferLabels(_Output):
    supplier_name: str
    product_name: str | None
    warehouse: str | None


class PurchaseContact(_Output):
    kind: Literal["phone", "email"]
    value: str
    href: str | None
    source_url: str | None


class PurchaseAllocation(_Output):
    id: UUID
    item_id: UUID
    supplier_id: UUID
    product_id: UUID
    offer_id: UUID
    shipment_id: UUID
    labels: PurchaseOfferLabels
    quantity: DecimalOutput
    unit: str
    sales_quantity: PurchaseQuantity
    packages: list[PurchasePackage]
    unit_price: PurchasePrice
    line_total: PurchaseMoney | None
    cost: PurchaseCost
    availability: Availability
    reasons: list[Reason]
    quote_saved: bool
    offer_quote_target_id: UUID | None


class PurchaseShipment(_Output):
    id: UUID
    supplier_id: UUID
    supplier_name: str
    warehouse_id: str | None
    warehouse: str | None
    method: Method
    coverage: Eligibility
    contacts: list[PurchaseContact]
    tariff: PurchasePrice
    cost: PurchaseCost
    arrives_by: date | None
    minimum_order: PurchaseQuantity | None
    free_from: PurchaseQuantity | None
    free_delivery_applied: bool
    reasons: list[Reason]
    quote_saved: bool


class PurchaseItemCoverage(_Output):
    item_id: UUID
    requested: PurchaseQuantity
    purchased: PurchaseQuantity
    surplus: PurchaseQuantity


class PurchaseItemIssue(_Output):
    item_id: UUID
    reason: Reason
    limit: PurchaseQuantity | None
    offer_id: UUID | None
    supplier_id: UUID | None
    product_id: UUID | None
    labels: PurchaseOfferLabels | None
    contacts: list[PurchaseContact]
    quote_target_id: UUID | None = Field(description="Target of a supplier answer before allocation, when supported.")
    quote_saved: bool


class PurchaseVariant(_Output):
    id: UUID
    status: Status
    allocations: list[PurchaseAllocation]
    shipments: list[PurchaseShipment]
    coverage: list[PurchaseItemCoverage]
    known_total: PurchaseMoney | None
    total: PurchaseMoney | None
    lower_total: PurchaseMoney | None
    upper_total: PurchaseMoney | None
    surplus: list[PurchaseItemCoverage]
    reasons: list[Reason]


class PurchaseCalculation(_Output):
    id: UUID
    order_id: UUID
    revision: int
    calculated_at: datetime
    search_complete: bool
    states_visited: int
    best_variant_id: UUID | None
    variants: list[PurchaseVariant]
    uncovered_items: list[PurchaseItemCoverage]
    item_issues: list[PurchaseItemIssue]
    unmatched_quote_target_ids: list[UUID]
