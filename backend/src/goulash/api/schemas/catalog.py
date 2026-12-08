"""Public catalog wire types and query vocabulary, also used by selections."""

from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator
from pydantic_core import PydanticCustomError

from goulash.application import catalog
from goulash.application.refresh import JobState
from goulash.domain.contact_status import ContactStatus
from goulash.domain.eligibility import Clarification, Eligibility
from goulash.domain.offers import Price, PriceKind, Quantity, Unit

Nonnegative = Annotated[Decimal, Field(ge=0, allow_inf_nan=False)]
TerritoryCode = Annotated[str, Field(min_length=1, max_length=80)]
UtcDateTime = Annotated[datetime, AfterValidator(lambda value: value.astimezone(UTC))]


class OfferContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    territory_code: TerritoryCode | None = Field(
        default=None, description="Territory code from the catalog. Omit or send any for any territory.",
    )
    quantity: Nonnegative | None = None
    quantity_unit: Literal["kg", "t", "bag", "piece"] | None = None

    @model_validator(mode="after")
    def check_pairs(self):
        if (self.quantity is None) != (self.quantity_unit is None):
            field = "quantity" if self.quantity is None else "quantity_unit"
            raise PydanticCustomError("paired_required", "Required when the paired field is set", {"field": field})
        return self

    def to_filters(self, service: catalog.Catalog) -> catalog.CatalogFilters:
        return catalog.CatalogFilters(
            territory=service.resolve_territory(self.territory_code),
            order=Quantity(self.quantity, self.quantity_unit) if self.quantity is not None else None,
        )


class RouteQuery(OfferContext):
    max_minimum: Nonnegative | None = None
    minimum_unit: Unit | None = None
    confirmed_delivery: bool | None = None
    delivery: catalog.DeliveryFilter | None = None
    max_free_delivery: Nonnegative | None = Field(default=None, description="Maximum free delivery threshold in RUB.")

    @model_validator(mode="after")
    def check_filter_pairs(self):
        if (self.max_minimum is None) != (self.minimum_unit is None):
            field = "max_minimum" if self.max_minimum is None else "minimum_unit"
            raise PydanticCustomError("paired_required", "Required when the paired field is set", {"field": field})
        if self.confirmed_delivery is not None and self.delivery is not None:
            raise PydanticCustomError(
                "conflicting_filters", "Use either delivery or confirmed_delivery", {"field": "delivery"},
            )
        return self

    def to_filters(self, service: catalog.Catalog) -> catalog.CatalogFilters:
        context = super().to_filters(service)
        delivery = self.delivery
        if self.confirmed_delivery is True:
            delivery = catalog.DeliveryFilter.CONFIRMED
        elif self.confirmed_delivery is False:
            delivery = catalog.DeliveryFilter.UNKNOWN
        return catalog.CatalogFilters(
            territory=context.territory,
            order=context.order,
            max_minimum=Quantity(self.max_minimum, self.minimum_unit) if self.max_minimum is not None else None,
            delivery=delivery,
            max_free_delivery=Quantity(self.max_free_delivery, Unit.RUB) if self.max_free_delivery is not None else None,
        )


class CatalogQuery(RouteQuery):
    category_id: UUID | None = None
    max_price: Nonnegative | None = Field(default=None, description="Maximum published price in RUB/kg.")
    price_known: bool | None = None
    price_kind: PriceKind | None = None
    documents: catalog.DocumentsFilter | None = None
    work_area_code: TerritoryCode | None = None
    work_area_known: bool | None = None
    has_comments: bool | None = None
    contact_status: ContactStatus | None = None
    wholesale: bool | None = None

    def to_filters(self, service: catalog.Catalog) -> catalog.CatalogFilters:
        context = super().to_filters(service)
        try:
            work_area = service.resolve_territory(self.work_area_code)
        except catalog.UnknownTerritory as error:
            raise catalog.UnknownTerritory(str(error), "work_area_code") from error
        return replace(
            context,
            category_id=self.category_id,
            max_price=Price(PriceKind.FIXED, self.max_price, "RUB", Unit.KG) if self.max_price is not None else None,
            price_known=self.price_known,
            price_kind=self.price_kind,
            documents=self.documents,
            work_area=work_area,
            work_area_known=self.work_area_known,
            has_comments=self.has_comments,
            contact_status=self.contact_status,
            wholesale=self.wholesale,
        )


class SearchQuery(CatalogQuery):
    category_id: UUID


class WireModel(BaseModel):
    model_config = ConfigDict(from_attributes=True, ser_json_temporal="iso8601")


class Author(WireModel):
    id: UUID
    display_name: str


class CategoryResponse(WireModel):
    id: UUID
    name: str
    author: Author | None


class CategoriesResponse(BaseModel):
    items: tuple[CategoryResponse, ...]


class TerritoryResponse(WireModel):
    code: str
    name: str
    kind: Literal["country", "region", "city"]
    parent_code: str | None


class TerritoriesResponse(BaseModel):
    items: tuple[TerritoryResponse, ...]


class Evidence(WireModel):
    url: str
    quote: str
    observed_at: UtcDateTime


class FactClaimResponse(WireModel):
    value: object
    evidence: Evidence


class DisputedFactResponse(WireModel):
    kind: str
    scope_key: str
    delivery_rule_id: UUID | None
    claims: tuple[FactClaimResponse, ...]


class ManualEvidence(WireModel):
    origin: Literal["manual"]
    author: Author | None


class Address(WireModel):
    text: str
    evidence: Evidence | None


class ContactResponse(WireModel):
    kind: str
    value: str
    href: str | None = Field(description="Actionable link, or null for a plain-text contact.")
    source_url: str | None


class SupplierResponse(WireModel):
    id: UUID
    name: str
    verification: Literal["verified", "unverified"]
    author: Author | None
    source_url: str | None
    updated_at: UtcDateTime | None
    refresh_available: bool
    direct_contacts: tuple[ContactResponse, ...] = Field(
        default_factory=tuple, exclude_if=lambda value: not value, description="Published phone numbers and email addresses.",
    )


class ProductResponse(WireModel):
    id: UUID
    supplier_id: UUID
    category_id: UUID
    name: str | None


class MinimumOrderResponse(WireModel):
    value: float
    unit: str
    evidence: Evidence | None
    kg_per_bag: float | None = Field(default=None, exclude_if=lambda value: value is None)


class PriceResponse(WireModel):
    kind: PriceKind
    amount: float | None = Field(default=None, exclude_if=lambda value: value is None)
    amount_to: float | None = Field(default=None, exclude_if=lambda value: value is None)
    currency: str | None = Field(default=None, exclude_if=lambda value: value is None)
    unit: str | None = Field(default=None, exclude_if=lambda value: value is None)
    evidence: Evidence | None = Field(default=None, exclude_if=lambda value: value is None)
    text: str | None = Field(default=None, exclude_if=lambda value: value is None)


class DocumentsResponse(WireModel):
    kind: catalog.DocumentKind
    url: str | None = Field(default=None, exclude_if=lambda value: value is None)
    evidence: Evidence | None = Field(default=None, exclude_if=lambda value: value is None)
    text: str | None = Field(default=None, exclude_if=lambda value: value is None)


class FreeDeliveryResponse(WireModel):
    value: float
    unit: str
    qualification: str | None = Field(default=None, exclude_if=lambda value: value is None)
    evidence: Evidence | None = Field(default=None, exclude_if=lambda value: value is None)


class LeadTimeResponse(WireModel):
    min: float | None = Field(default=None, exclude_if=lambda value: value is None)
    max: float | None = Field(default=None, exclude_if=lambda value: value is None)
    unit: str | None = Field(default=None, exclude_if=lambda value: value is None)
    day_basis: str | None = Field(default=None, exclude_if=lambda value: value is None)
    start: str | None = Field(default=None, exclude_if=lambda value: value is None)
    end: str | None = Field(default=None, exclude_if=lambda value: value is None)
    text: str | None = Field(default=None, exclude_if=lambda value: value is None)
    evidence: Evidence | None = Field(default=None, exclude_if=lambda value: value is None)


class ScheduleResponse(WireModel):
    days_per_week: int | None = Field(default=None, exclude_if=lambda value: value is None)
    days: list[str] | None = Field(default=None, exclude_if=lambda value: value is None)
    frequency: str | None = Field(default=None, exclude_if=lambda value: value is None)
    windows: list[str] | None = Field(default=None, exclude_if=lambda value: value is None)
    order_cutoff: str | None = Field(default=None, exclude_if=lambda value: value is None)
    text: str | None = Field(default=None, exclude_if=lambda value: value is None)
    evidence: Evidence | None = Field(default=None, exclude_if=lambda value: value is None)


class PickupResponse(WireModel):
    address: str | None = None
    minimum_order: MinimumOrderResponse | None = None
    opening_hours: str | None = Field(default=None, exclude_if=lambda value: value is None)
    evidence: Evidence | None = None


class DeliveryResponse(WireModel):
    method: Literal["supplier", "carrier", "pickup"]
    territory_codes: tuple[str, ...]
    excluded_territory_codes: tuple[str, ...]
    evidence: Evidence | ManualEvidence | None
    tariff: PriceResponse | None
    free_delivery_from: FreeDeliveryResponse | None
    lead_time: LeadTimeResponse | None
    schedule: ScheduleResponse | None
    pickup: PickupResponse | None
    address_exceptions: tuple[str, ...] = Field(default=(), exclude_if=lambda value: not value)
    dispatch_location: str | None = Field(default=None, exclude_if=lambda value: value is None)


class OfferResponse(WireModel):
    id: UUID
    supplier_product_id: UUID
    warehouse: str | None
    minimum_order: MinimumOrderResponse | None
    price: PriceResponse
    documents: DocumentsResponse
    delivery: DeliveryResponse | None
    delivery_options: tuple[DeliveryResponse, ...] = Field(default=(), exclude_if=lambda value: not value)
    pickup_available: bool | None = Field(
        default=None, exclude_if=lambda value: value is None,
        description="Whether pickup is available. Omitted when unknown.",
    )
    wholesale: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    author: Author | None = Field(default=None, exclude_if=lambda value: value is None)
    disputed: tuple[DisputedFactResponse, ...] = Field(default=(), exclude_if=lambda value: not value)

    @classmethod
    def from_evaluated(cls, item: catalog.EvaluatedOffer):
        return cls.from_offer(item.row.offer, item.minimum_order, item.delivery)

    @classmethod
    def from_offer(
        cls, offer: catalog.Offer, minimum: catalog.MinimumOrder | None, delivery: catalog.Delivery | None,
    ):
        other_options = tuple(option for option in offer.delivery_rules if option != delivery)
        return cls(
            id=offer.id, supplier_product_id=offer.supplier_product_id, warehouse=offer.warehouse,
            minimum_order=minimum, price=offer.price, documents=offer.documents, delivery=delivery,
            delivery_options=other_options,
            pickup_available=offer.pickup_available,
            wholesale=offer.wholesale, author=offer.author, disputed=offer.disputed,
        )


class Result(StrEnum):
    ELIGIBLE = "eligible"
    CLARIFY = "clarify"
    INELIGIBLE = "ineligible"


class MinimumResult(StrEnum):
    MATCHES = "matches"
    EXCEEDS = "exceeds"
    UNKNOWN = "unknown"
    INCOMPARABLE = "incomparable"
    NOT_REQUESTED = "not_requested"


class DeliveryResult(StrEnum):
    CONFIRMED = "confirmed"
    PARTIAL = "partial"
    MANUAL = "manual"
    UNKNOWN = "unknown"
    EXCLUDED = "excluded"
    NOT_REQUESTED = "not_requested"


class AssessmentResponse(BaseModel):
    result: Result
    minimum: MinimumResult
    delivery: DeliveryResult

    @classmethod
    def from_assessment(cls, assessment):
        result = {
            Eligibility.MATCH: Result.ELIGIBLE,
            Eligibility.CLARIFY: Result.CLARIFY,
            Eligibility.EXCLUDED: Result.INELIGIBLE,
        }[assessment.status]
        minimum = MinimumResult.NOT_REQUESTED
        if assessment.minimum is not None:
            minimum = {
                Eligibility.MATCH: MinimumResult.MATCHES,
                Eligibility.EXCLUDED: MinimumResult.EXCEEDS,
                Eligibility.CLARIFY: (
                    MinimumResult.INCOMPARABLE
                    if assessment.minimum.reason == Clarification.MINIMUM_INCOMPARABLE
                    else MinimumResult.UNKNOWN
                ),
            }[assessment.minimum.status]
        delivery = DeliveryResult.NOT_REQUESTED
        if assessment.delivery is not None:
            delivery = {
                Eligibility.MATCH: DeliveryResult.CONFIRMED,
                Eligibility.EXCLUDED: DeliveryResult.EXCLUDED,
                Eligibility.CLARIFY: {
                    Clarification.DELIVERY_PARTIAL: DeliveryResult.PARTIAL,
                    Clarification.DELIVERY_MANUAL: DeliveryResult.MANUAL,
                }.get(assessment.delivery.reason, DeliveryResult.UNKNOWN),
            }[assessment.delivery.status]
        return cls(result=result, minimum=minimum, delivery=delivery)


class SearchItem(BaseModel):
    supplier: SupplierResponse
    product: ProductResponse
    offer: OfferResponse
    contact: ContactResponse | None
    assessment: AssessmentResponse
    comment_count: int
    contact_status: ContactStatus | None
    selected: bool | None

    @classmethod
    def from_evaluated(cls, item: catalog.EvaluatedOffer):
        return cls(
            supplier=item.row.supplier, product=item.row.product, offer=OfferResponse.from_evaluated(item),
            contact=item.row.contact, assessment=AssessmentResponse.from_assessment(item.assessment),
            comment_count=item.row.comment_count, contact_status=item.contact_status, selected=item.selected,
        )


class SearchResponse(BaseModel):
    items: tuple[SearchItem, ...]


class CardOffer(BaseModel):
    offer: OfferResponse
    assessment: AssessmentResponse
    selected: bool | None


class CardProduct(BaseModel):
    product: ProductResponse
    contact_status: ContactStatus | None
    offers: list[CardOffer]


class LastRefresh(WireModel):
    id: UUID
    status: JobState
    finished_at: UtcDateTime | None


class SupplierCardResponse(BaseModel):
    supplier: SupplierResponse
    contact: ContactResponse | None
    comment_count: int
    last_refresh: LastRefresh | None
    office_address: Address | None
    products: list[CardProduct]
    disputed: tuple[DisputedFactResponse, ...] = Field(default=(), exclude_if=lambda value: not value)

    @classmethod
    def from_card(cls, result: catalog.EvaluatedCard):
        card = result.card
        products = {}
        for item in result.items:
            if item.row.product.id not in products:
                products[item.row.product.id] = CardProduct(
                    product=item.row.product, contact_status=item.contact_status, offers=[],
                )
            products[item.row.product.id].offers.append(
                CardOffer(
                    offer=OfferResponse.from_evaluated(item),
                    assessment=AssessmentResponse.from_assessment(item.assessment), selected=item.selected,
                )
            )
        return cls(
            supplier=card.supplier, contact=card.contact, comment_count=card.comment_count,
            last_refresh=card.last_refresh, office_address=card.office_address, products=list(products.values()),
            disputed=card.disputed,
        )


class ErrorField(BaseModel):
    field: str
    code: str


class ErrorDetails(BaseModel):
    code: str
    message: str
    fields: list[ErrorField] | None = Field(default=None, exclude_if=lambda value: value is None)


class CatalogError(BaseModel):
    error: ErrorDetails
