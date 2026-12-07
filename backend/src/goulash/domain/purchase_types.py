"""Immutable inputs and outputs of the purchase calculation."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from goulash.domain.eligibility import Eligibility
from goulash.domain.offers import PriceKind

PHYSICAL_UNITS = frozenset({"g", "kg", "t", "ml", "l", "piece"})
PACKAGE_UNITS = frozenset({"bag", "pack", "box", "pallet"})


def _decimal(value: Decimal, *, positive: bool = False) -> None:
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0 or (positive and not value):
        raise ValueError("Expected a finite nonnegative Decimal" if not positive else "Expected a positive Decimal")


@dataclass(frozen=True, slots=True)
class Quantity:
    value: Decimal
    unit: str

    def __post_init__(self) -> None:
        _decimal(self.value)


@dataclass(frozen=True, slots=True)
class Package:
    unit: str
    content: Quantity

    def __post_init__(self) -> None:
        if self.unit not in PACKAGE_UNITS or self.content.unit not in PHYSICAL_UNITS:
            raise ValueError("Expected a package code and its physical contents")
        _decimal(self.content.value, positive=True)
        if self.content.unit == "piece" and self.content.value % 1:
            raise ValueError("Package contents in pieces must be whole")


class Vat(StrEnum):
    UNKNOWN = "unknown"
    INCLUDED = "included"
    EXCLUDED = "excluded"
    EXEMPT = "exempt"


class Basis(StrEnum):
    CATALOG = "catalog"
    QUOTED = "quoted"


@dataclass(frozen=True, slots=True, kw_only=True)
class Price:
    kind: PriceKind = PriceKind.UNKNOWN
    amount: Decimal | None = None
    amount_to: Decimal | None = None
    unit: str | None = None
    currency: str | None = None
    vat: Vat = Vat.UNKNOWN
    vat_rate: Decimal | None = None  # Percentage, e.g. Decimal("20").
    basis: Basis = Basis.CATALOG
    evidence: str | None = None
    observed_on: date | None = None

    def __post_init__(self) -> None:
        for value in (self.amount, self.amount_to, self.vat_rate):
            if value is not None:
                _decimal(value)
        if self.amount is not None and self.amount_to is not None and self.amount_to < self.amount:
            raise ValueError("Reversed price range")


@dataclass(frozen=True, slots=True)
class Destination:
    territory_code: str | None
    address: str | None = None


@dataclass(frozen=True, slots=True)
class Need:
    id: UUID
    category_id: UUID
    quantity: Quantity
    product_id: UUID | None = None

    def __post_init__(self) -> None:
        _decimal(self.quantity.value, positive=True)
        if self.quantity.unit not in (PHYSICAL_UNITS | PACKAGE_UNITS):
            raise ValueError("Unknown purchase unit")
        if self.quantity.unit in (PACKAGE_UNITS | {"piece"}) and self.quantity.value % 1:
            raise ValueError("Expected whole pieces or packages")


@dataclass(frozen=True, slots=True)
class Order:
    id: UUID
    destination: Destination
    items: tuple[Need, ...]
    needed_by: date | None = None


class Method(StrEnum):
    SUPPLIER = "supplier"
    PICKUP = "pickup"
    EXTERNAL = "external"


@dataclass(frozen=True, slots=True, kw_only=True)
class LeadTime:
    maximum: int
    unit: str  # hour, day, business_day
    starts_at: str
    ends_at: str  # delivery, pickup_ready, dispatch
    starts_on: date | datetime | None = None
    working_weekdays: frozenset[int] | None = None  # Monday = 0.
    non_working_dates: frozenset[date] = frozenset()

    def __post_init__(self) -> None:
        if self.maximum < 0 or self.unit not in {"hour", "day", "business_day"}:
            raise ValueError("Invalid lead time")
        if self.working_weekdays is not None and (
            not self.working_weekdays or not self.working_weekdays <= frozenset(range(7))
        ):
            raise ValueError("Invalid working weekdays")


@dataclass(frozen=True, slots=True, kw_only=True)
class Delivery:
    method: Method
    coverage: Eligibility = Eligibility.CLARIFY
    scope_key: str | None = None  # Verified route/rule identity for this destination.
    option_key: str | None = None  # Distinguishes alternatives within the same method/scope.
    tariff: Price = Price()
    minimum_order: Quantity | None = None
    free_from: Quantity | None = None
    free_coverage: Eligibility | None = None  # None inherits this route's coverage.
    distance_km: Decimal | None = None
    arrives_by: date | None = None
    lead_time: LeadTime | None = None

    def __post_init__(self) -> None:
        if self.distance_km is not None:
            _decimal(self.distance_km)
        if any(rule is not None and rule.unit not in (PHYSICAL_UNITS | PACKAGE_UNITS | {"rub"})
               for rule in (self.minimum_order, self.free_from)):
            raise ValueError("Shipment thresholds require a purchase unit or RUB")


@dataclass(frozen=True, slots=True, kw_only=True)
class Candidate:
    offer_id: UUID
    supplier_id: UUID
    product_id: UUID
    category_id: UUID
    warehouse_id: str | None
    sale_unit: str | None
    packages: tuple[Package, ...] = ()
    sale_step: Decimal | None = None  # In sale_unit. None supplies no published step.
    minimum: Quantity | None = None  # Explicit zero means no minimum.
    stock: Quantity | None = None
    price: Price = Price()
    deliveries: tuple[Delivery, ...] = ()  # Each assessed for Order.destination.

    def __post_init__(self) -> None:
        if self.sale_unit is not None and self.sale_unit not in (PHYSICAL_UNITS | PACKAGE_UNITS):
            raise ValueError("Unknown sales unit")
        if self.sale_step is not None:
            _decimal(self.sale_step, positive=True)
            if self.sale_unit in (PACKAGE_UNITS | {"piece"}) and self.sale_step % 1:
                raise ValueError("Expected a whole sales step")
        if len({p.unit for p in self.packages}) != len(self.packages):
            raise ValueError("Duplicate package unit")
        delivery_keys = {(d.method, d.scope_key, d.option_key) for d in self.deliveries}
        if len(delivery_keys) != len(self.deliveries):
            raise ValueError("Delivery alternatives must have distinct keys")


class Reason(StrEnum):
    NO_OFFER = "no_offer"
    QUANTITY_UNCOVERED = "quantity_uncovered"
    SALE_UNIT_UNKNOWN = "sale_unit_unknown"
    UNIT_INCOMPATIBLE = "unit_incompatible"
    PACKAGE_UNKNOWN = "package_unknown"
    MINIMUM_UNKNOWN = "minimum_unknown"
    MIN_ORDER = "min_order"
    INSUFFICIENT_STOCK = "insufficient_stock"
    AVAILABILITY_UNKNOWN = "availability_unknown"
    PRICE_UNKNOWN = "price_unknown"
    PRICE_ON_REQUEST = "price_on_request"
    PRICE_NOT_FIXED = "price_not_fixed"
    PRICE_UNIT_UNKNOWN = "price_unit_unknown"
    CURRENCY_UNSUPPORTED = "currency_unsupported"
    VAT_UNKNOWN = "vat_unknown"
    DELIVERY_UNKNOWN = "delivery_unknown"
    DELIVERY_ON_REQUEST = "delivery_on_request"
    DELIVERY_NOT_FIXED = "delivery_not_fixed"
    DELIVERY_UNIT_UNKNOWN = "delivery_unit_unknown"
    ZONE_UNKNOWN = "zone_unknown"
    ZONE_EXCLUDED = "zone_excluded"
    WAREHOUSE_UNKNOWN = "warehouse_unknown"
    THRESHOLD_UNKNOWN = "threshold_unknown"
    DEADLINE_UNKNOWN = "deadline_unknown"
    DEADLINE_MISSED = "deadline_missed"
    OVERAGE_CONFIRMATION_REQUIRED = "overage_confirmation_required"


class Availability(StrEnum):
    CONFIRMED = "confirmed"
    UNKNOWN = "unknown"


class Status(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"


@dataclass(frozen=True, slots=True)
class ItemTarget:
    order_id: UUID
    destination: Destination
    item_id: UUID
    requested: Quantity
    category_id: UUID
    requested_product_id: UUID | None
    offer_id: UUID
    supplier_id: UUID
    product_id: UUID
    warehouse_id: str | None
    quantity: Quantity  # Sales units, including actual package count.
    packages: tuple[Package, ...]


@dataclass(frozen=True, slots=True)
class ShipmentTarget:
    method: Method  # Original method, including after an external rate is quoted.
    scope_key: str | None
    option_key: str | None
    allocations: tuple[ItemTarget, ...]


@dataclass(frozen=True, slots=True)
class ItemQuote:
    target: ItemTarget
    price: Price | None = None
    availability_confirmed: bool = False


@dataclass(frozen=True, slots=True)
class ShipmentQuote:
    target: ShipmentTarget
    tariff: Price | None = None
    arrives_by: date | None = None
    coverage: Eligibility | None = None
    method: Method | None = None  # EXTERNAL when replacing the original method.

    def __post_init__(self) -> None:
        if self.method not in (None, Method.EXTERNAL):
            raise ValueError("A shipment quote can set the external delivery method")


@dataclass(frozen=True, slots=True)
class Cost:
    # RUB with applicable VAT. Estimates are independent of confirmed values and bounds.
    amount: Decimal | None = None
    lower: Decimal | None = None
    upper: Decimal | None = None
    estimate: Decimal | None = None


@dataclass(frozen=True, slots=True)
class Allocation:
    id: UUID
    target: ItemTarget
    shipment_id: UUID
    quantity: Quantity  # In the requested unit.
    unit_price: Price
    cost: Cost
    availability: Availability
    reasons: tuple[Reason, ...]


@dataclass(frozen=True, slots=True)
class Shipment:
    id: UUID
    target: ShipmentTarget
    supplier_id: UUID
    warehouse_id: str | None
    method: Method
    coverage: Eligibility
    tariff: Price
    cost: Cost
    arrives_by: date | None
    minimum_order: Quantity | None
    free_from: Quantity | None
    free_delivery_applied: bool
    reasons: tuple[Reason, ...]


@dataclass(frozen=True, slots=True)
class ItemCoverage:
    item_id: UUID
    requested: Quantity
    purchased: Quantity

    @property
    def surplus(self) -> Quantity:
        return Quantity(max(Decimal(0), self.purchased.value - self.requested.value), self.requested.unit)


@dataclass(frozen=True, slots=True)
class ItemIssue:
    item_id: UUID
    reason: Reason
    offer_id: UUID | None = None
    limit: Quantity | None = None


@dataclass(frozen=True, slots=True)
class Variant:
    id: UUID
    status: Status
    allocations: tuple[Allocation, ...]
    shipments: tuple[Shipment, ...]
    coverage: tuple[ItemCoverage, ...]
    known_total: Decimal | None
    total: Decimal | None
    lower_total: Decimal | None
    upper_total: Decimal | None
    surplus: tuple[ItemCoverage, ...]
    reasons: tuple[Reason, ...]


@dataclass(frozen=True, slots=True)
class Calculation:
    variants: tuple[Variant, ...]
    best_variant_id: UUID | None
    search_complete: bool
    states_visited: int
    uncovered_items: tuple[ItemCoverage, ...]
    item_issues: tuple[ItemIssue, ...]
    unmatched_quote_targets: tuple[ItemTarget | ShipmentTarget, ...]
