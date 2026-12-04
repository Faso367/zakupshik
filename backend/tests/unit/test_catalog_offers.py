from decimal import Decimal

import pytest

from goulash.domain.eligibility import (
    Assessment,
    Clarification,
    DeliveryZone,
    Eligibility,
    Territory,
    assess_minimum,
    assess_zone,
)
from goulash.domain.offers import Price, PriceKind, Quantity, Unit, at_most, price_at_most

RUSSIA = Territory("RU")
REGION = Territory("RU-SVE", (RUSSIA.code,))
CITY = Territory("RU-SVE-EKB", (REGION.code, RUSSIA.code))
OTHER_CITY = Territory("RU-SVE-NT", (REGION.code, RUSSIA.code))
ORDER = Quantity(Decimal(500), Unit.KG)
CITY_DELIVERY = assess_zone(DeliveryZone(CITY, source_confirmed=True), CITY)


@pytest.mark.parametrize(
    ("minimum_kg", "expected"),
    [(499, Eligibility.MATCH), (500, Eligibility.MATCH), (501, Eligibility.EXCLUDED)],
)
def test_u01_minimum_boundary(minimum_kg, expected):
    minimum = assess_minimum(Quantity(Decimal(minimum_kg), Unit.KG), ORDER)
    assert Assessment(CITY_DELIVERY, minimum).status == expected


@pytest.mark.parametrize(
    ("minimum", "bag_weight_kg", "status", "reason"),
    [
        (Quantity(Decimal("0.5"), Unit.TONNE), None, Eligibility.MATCH, None),
        (Quantity(Decimal(10), Unit.BAG), Decimal(50), Eligibility.MATCH, None),
        (
            Quantity(Decimal(10), Unit.BAG),
            None,
            Eligibility.CLARIFY,
            Clarification.MINIMUM_INCOMPARABLE,
        ),
        (
            Quantity(Decimal(1000), Unit.RUB),
            None,
            Eligibility.CLARIFY,
            Clarification.MINIMUM_INCOMPARABLE,
        ),
    ],
)
def test_u02_offer_units(minimum, bag_weight_kg, status, reason):
    result = assess_minimum(minimum, ORDER, bag_weight_kg)
    assert result is not None
    assert (result.status, result.reason) == (status, reason)
    assert at_most(Quantity(Decimal(20_000), Unit.RUB), Quantity(Decimal(20_000), Unit.RUB))


def test_u03_two_warehouses_remain_separate():
    first = Assessment(CITY_DELIVERY, assess_minimum(Quantity(Decimal(1), Unit.TONNE), ORDER))
    second = Assessment(assess_zone(DeliveryZone(None), CITY), assess_minimum(Quantity(Decimal(200), Unit.KG), ORDER))
    assert first.status == Eligibility.EXCLUDED
    assert second.status == Eligibility.CLARIFY
    assert second.reasons == (Clarification.DELIVERY_UNKNOWN,)


@pytest.mark.parametrize(
    ("zone", "target", "status", "reason"),
    [
        (DeliveryZone(None), CITY, Eligibility.CLARIFY, Clarification.DELIVERY_UNKNOWN),
        (DeliveryZone(REGION, source_confirmed=True), CITY, Eligibility.MATCH, None),
        (DeliveryZone(REGION, (CITY,), source_confirmed=True), CITY, Eligibility.EXCLUDED, None),
        (DeliveryZone(CITY, source_confirmed=True), REGION, Eligibility.CLARIFY, Clarification.DELIVERY_PARTIAL),
        (DeliveryZone(REGION, (CITY,), source_confirmed=True), REGION, Eligibility.CLARIFY, Clarification.DELIVERY_PARTIAL),
        (DeliveryZone(REGION, has_address_exclusions=True, source_confirmed=True), CITY, Eligibility.CLARIFY, Clarification.DELIVERY_PARTIAL),
        (DeliveryZone(REGION, manual=True), CITY, Eligibility.CLARIFY, Clarification.DELIVERY_MANUAL),
        (DeliveryZone(OTHER_CITY, source_confirmed=True), CITY, Eligibility.EXCLUDED, None),
    ],
)
def test_u04_geography(zone, target, status, reason):
    result = assess_zone(zone, target)
    assert (result.status, result.reason) == (status, reason)


@pytest.mark.parametrize(
    ("price", "bag_weight_kg", "expected"),
    [
        (Price(PriceKind.FIXED, Decimal("64.2"), "RUB", Unit.KG), None, True),
        (Price(PriceKind.ON_REQUEST), None, False),
        (Price(PriceKind.UNKNOWN), None, False),
        (Price(PriceKind.FROM, Decimal(50), "RUB", Unit.KG), None, False),
        (Price(PriceKind.RANGE, Decimal(50), "RUB", Unit.KG, Decimal(66)), None, False),
        (Price(PriceKind.RANGE, Decimal(50), "RUB", Unit.KG, Decimal(65)), None, True),
        (Price(PriceKind.FIXED, Decimal(3250), "RUB", Unit.BAG), Decimal(50), True),
        (Price(PriceKind.FIXED, Decimal(3250), "RUB", Unit.BAG), None, False),
        (Price(PriceKind.FIXED, Decimal(10), "USD", Unit.KG), None, False),
    ],
)
def test_u05_price_ceiling(price, bag_weight_kg, expected):
    ceiling = Price(PriceKind.FIXED, Decimal(65), "RUB", Unit.KG)
    assert price_at_most(price, ceiling, bag_weight_kg) is expected
    assert at_most(Quantity(Decimal(20), Unit.TONNE), Quantity(Decimal(20_000), Unit.RUB)) is None


def test_order_and_territory_are_optional():
    result = Assessment(None, assess_minimum(None, None))
    assert result.status == Eligibility.MATCH
    assert result.confirmed_conditions == 0
    assert result.reasons == ()
