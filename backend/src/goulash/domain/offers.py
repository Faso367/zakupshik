"""Values and comparisons shared by catalog, selection, and comparison."""

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum


class Unit(StrEnum):
    KG = "kg"
    TONNE = "t"
    BAG = "bag"
    PIECE = "piece"
    RUB = "rub"


class PriceKind(StrEnum):
    UNKNOWN = "unknown"
    ON_REQUEST = "on_request"
    FIXED = "fixed"
    ESTIMATE = "estimate"
    FROM = "from"
    RANGE = "range"


@dataclass(frozen=True)
class Quantity:
    value: Decimal
    unit: Unit | str


@dataclass(frozen=True)
class Price:
    kind: PriceKind
    amount: Decimal | None = None
    currency: str | None = None
    unit: Unit | str | None = None
    amount_to: Decimal | None = None


def kilograms(quantity: Quantity, bag_weight_kg: Decimal | None = None) -> Decimal | None:
    if quantity.unit == Unit.KG:
        return quantity.value
    if quantity.unit == Unit.TONNE:
        return quantity.value * 1000
    if quantity.unit == Unit.BAG and bag_weight_kg is not None and bag_weight_kg > 0:
        return quantity.value * bag_weight_kg
    return None


def at_most(
    value: Quantity,
    limit: Quantity,
    bag_weight_kg: Decimal | None = None,
) -> bool | None:
    """Return None if the dimensions or the offered pack size prevent comparison."""
    if value.unit == limit.unit:
        return value.value <= limit.value
    value_kg = kilograms(value, bag_weight_kg)
    limit_kg = kilograms(limit, bag_weight_kg)
    if value_kg is None or limit_kg is None:
        return None
    return value_kg <= limit_kg


def price_at_most(
    price: Price,
    limit: Price,
    bag_weight_kg: Decimal | None = None,
) -> bool:
    if price.currency is None or price.currency != limit.currency:
        return False
    if price.kind in (PriceKind.UNKNOWN, PriceKind.ON_REQUEST, PriceKind.FROM):
        return False
    upper_bound = price.amount_to if price.kind == PriceKind.RANGE else price.amount
    if upper_bound is None or price.unit is None or limit.amount is None or limit.unit is None:
        return False
    if price.unit == limit.unit:
        return upper_bound <= limit.amount
    offered_unit_kg = kilograms(Quantity(Decimal(1), price.unit), bag_weight_kg)
    limit_unit_kg = kilograms(Quantity(Decimal(1), limit.unit), bag_weight_kg)
    if offered_unit_kg is None or limit_unit_kg is None:
        return False
    return upper_bound * limit_unit_kg <= limit.amount * offered_unit_kg
