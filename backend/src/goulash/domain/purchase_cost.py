"""Exact ratios for unit conversions and money rounded to kopecks."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from fractions import Fraction

from goulash.domain.offers import PriceKind
from goulash.domain.purchase_types import Cost, LeadTime, Package, Price, Quantity, Reason, Vat

# A physical unit is its dimension and its scale relative to kg, l or piece.
_UNITS = {
    "g": ("mass", Decimal("0.001")), "kg": ("mass", Decimal(1)), "t": ("mass", Decimal(1000)),
    "ml": ("volume", Decimal("0.001")), "l": ("volume", Decimal(1)),
    "piece": ("count", Decimal(1)),
}


def _scale(unit: str, packages: tuple[Package, ...]) -> tuple[str, Decimal] | None:
    for package in packages:
        if package.unit == unit:
            dimension, scale = _UNITS[package.content.unit]
            return dimension, scale * package.content.value
    return _UNITS.get(unit)


def unit_ratio(source: str, target: str, packages: tuple[Package, ...]) -> Fraction | None:
    if source == target:
        return Fraction(1)
    left, right = _scale(source, packages), _scale(target, packages)
    if left is None or right is None or left[0] != right[0]:
        return None
    return Fraction(left[1]) / Fraction(right[1])


def convert(quantity: Quantity, unit: str, packages: tuple[Package, ...]) -> Fraction | None:
    ratio = unit_ratio(quantity.unit, unit, packages)
    return Fraction(quantity.value) * ratio if ratio is not None else None


def decimal_value(value: Fraction) -> Decimal:
    """The search uses finite Decimal steps and only exact quotients for quantities."""
    result = Decimal(value.numerator) / Decimal(value.denominator)
    if Fraction(result) != value:
        raise ArithmeticError("Quantity is not representable as a finite Decimal")
    return result


def _money(value: Fraction) -> Decimal:
    # Multiply the exact ratio before rounding, even for prices per uneven package sizes.
    kopecks = (value * 100 + Fraction(1, 2)) // 1
    return Decimal(kopecks).scaleb(-2)


def gross_multiplier(price: Price) -> Fraction | None:
    if price.vat in (Vat.INCLUDED, Vat.EXEMPT):
        return Fraction(1)
    if price.vat == Vat.EXCLUDED and price.vat_rate is not None:
        return 1 + Fraction(price.vat_rate) / 100
    return None


def price_cost(price: Price, count: Fraction | None, *, delivery: bool = False) -> tuple[Cost, tuple[Reason, ...]]:
    missing, requested, indicative, unit_missing = (
        (Reason.DELIVERY_UNKNOWN, Reason.DELIVERY_ON_REQUEST, Reason.DELIVERY_NOT_FIXED,
         Reason.DELIVERY_UNIT_UNKNOWN) if delivery else
        (Reason.PRICE_UNKNOWN, Reason.PRICE_ON_REQUEST, Reason.PRICE_NOT_FIXED, Reason.PRICE_UNIT_UNKNOWN)
    )
    if price.kind == PriceKind.ON_REQUEST:
        return Cost(), (requested,)
    if price.kind == PriceKind.UNKNOWN or price.amount is None:
        return Cost(), (missing,)
    reasons = []
    if price.kind != PriceKind.FIXED:
        reasons.append(indicative)
    if price.currency != "RUB":
        reasons.append(Reason.CURRENCY_UNSUPPORTED)
    if count is None:
        reasons.append(unit_missing)
    factor = gross_multiplier(price)
    if delivery and price.kind == PriceKind.FIXED and price.amount == 0:
        factor = Fraction(1)
    if factor is None:
        reasons.append(Reason.VAT_UNKNOWN)
    if price.currency != "RUB" or count is None or factor is None:
        return Cost(), tuple(reasons)
    multiplier = count * factor
    amount = _money(Fraction(price.amount) * multiplier)
    if price.kind == PriceKind.FIXED:
        return Cost(amount, amount, amount), ()
    if price.kind == PriceKind.ESTIMATE:
        return Cost(estimate=amount), tuple(reasons)
    upper = _money(Fraction(price.amount_to) * multiplier) if (
        price.kind == PriceKind.RANGE and price.amount_to is not None
    ) else None
    return Cost(lower=amount, upper=upper), tuple(reasons)


def upper_date(lead: LeadTime, calculated_on: date) -> date | None:
    start = calculated_on if lead.starts_at == "calculation" else lead.starts_on
    if start is None:
        return None
    if lead.unit == "hour":
        if not isinstance(start, datetime):
            return None
        return (start + timedelta(hours=lead.maximum)).date()
    if isinstance(start, datetime):
        start = start.date()
    if lead.unit == "day":
        return start + timedelta(days=lead.maximum)
    if lead.working_weekdays is None:
        return None
    days = lead.maximum
    while days:
        start += timedelta(days=1)
        if start.weekday() in lead.working_weekdays and start not in lead.non_working_dates:
            days -= 1
    return start
