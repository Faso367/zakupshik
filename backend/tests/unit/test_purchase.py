from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from itertools import product
from uuid import UUID

import pytest

from goulash.domain.eligibility import Eligibility
from goulash.domain.offers import PriceKind
from goulash.domain.purchase import calculate
from goulash.domain.purchase_types import (
    Availability,
    Basis,
    Candidate,
    Delivery,
    Destination,
    ItemQuote,
    LeadTime,
    Method,
    Need,
    Order,
    Package,
    Price,
    Quantity,
    Reason,
    ShipmentQuote,
    Status,
    Vat,
)

CALCULATED = date(2026, 12, 4)
DESTINATION = Destination("ekb", "Тестовый адрес")
CATEGORY = UUID(int=10)


def qty(value, unit="kg"):
    return Quantity(Decimal(value), unit)


def fixed(amount, unit="kg", **kwargs):
    return Price(kind=PriceKind.FIXED, amount=Decimal(amount), unit=unit,
                 **({"currency": "RUB", "vat": Vat.INCLUDED} | kwargs))


def route(amount="0", scope="main", **kwargs):
    defaults = {"method": Method.SUPPLIER, "coverage": Eligibility.MATCH,
                "scope_key": scope, "tariff": fixed(amount, "trip")}
    return Delivery(**(defaults | kwargs))


def offer(number, *, unit="kg", supplier=None, warehouse=None, **kwargs):
    defaults = {
        "offer_id": UUID(int=100 + number),
        "supplier_id": UUID(int=200 + (supplier if supplier is not None else number)),
        "product_id": UUID(int=300 + number),
        "category_id": CATEGORY,
        "warehouse_id": warehouse or f"warehouse-{number}",
        "sale_unit": unit,
        "minimum": qty("0", unit),
        "stock": qty("1000", unit),
        "price": fixed("1", unit),
        "deliveries": (route(),),
    }
    return Candidate(**(defaults | kwargs))


def need(number=1, amount="100", unit="kg", product_id=None):
    return Need(UUID(int=number), CATEGORY, qty(amount, unit), product_id)


def order(*needs, deadline=None):
    return Order(UUID(int=1000), DESTINATION, needs, deadline)


def run(purchase, *offers, **kwargs):
    assert len(purchase.items) == len(offers)
    return calculate(purchase, dict(zip((item.id for item in purchase.items), offers, strict=True)),
                     calculated_on=CALCULATED, **kwargs)


def best(result):
    return next(variant for variant in result.variants if variant.id == result.best_variant_id)


def test_exact_60_plus_40_and_separate_125_with_surplus():
    flour = need()
    bag = Package("bag", qty("25"))
    result = run(order(flour), (
        offer(1, stock=qty("60"), sale_step=Decimal("10"), price=fixed("64.20")),
        offer(2, stock=qty("40"), sale_step=Decimal("10"), price=fixed("65.00")),
        offer(3, unit="bag", packages=(bag,), minimum=qty("5", "bag"), price=fixed("1625", "bag")),
    ))
    split, surplus = result.variants

    assert result.search_complete
    assert split.id == result.best_variant_id
    assert {row.quantity.value for row in split.allocations} == {Decimal("60"), Decimal("40")}
    assert {row.cost.amount for row in split.allocations} == {Decimal("3852"), Decimal("2600")}
    assert split.total == Decimal("6452.00")
    assert len(split.shipments) == 2
    assert split.surplus == ()
    assert surplus.allocations[0].target.quantity == qty("5", "bag")
    assert surplus.surplus[0].purchased == qty("125")
    assert surplus.surplus[0].surplus == qty("25")
    assert surplus.total == Decimal("8125")
    assert surplus.reasons == (Reason.OVERAGE_CONFIRMATION_REQUIRED,)
    assert result.item_issues[-1].limit == qty("5", "bag")


def test_units_exact_product_and_facility_cost_are_preserved():
    flour = offer(1, unit="bag", packages=(Package("bag", qty("25000", "g")),),
                  price=fixed("64.20"))
    eggs = offer(2, unit="box", packages=(Package("box", qty("30", "piece")),),
                 price=fixed("4.25", "piece"))
    result = run(order(need(amount="0.1", unit="t", product_id=flour.product_id),
                       need(2, "300", "piece")), (flour, offer(3)), (eggs,))
    outcome = best(result)

    assert [row.target.quantity for row in outcome.allocations] == [qty("4", "bag"), qty("10", "box")]
    assert [row.quantity for row in outcome.allocations] == [qty("0.1", "t"), qty("300", "piece")]
    assert [row.cost.amount for row in outcome.allocations] == [Decimal("6420.00"), Decimal("1275.00")]


@pytest.mark.parametrize("requested_unit", ["kg", "pallet"])
def test_unknown_pallet_does_not_prove_a_usable_quantity(requested_unit):
    result = run(order(need(amount="1", unit=requested_unit)), (offer(1, unit="pallet"),))
    assert result.best_variant_id is None
    if requested_unit == "kg":
        assert result.uncovered_items[0].purchased == qty("0")
        assert result.item_issues[0].reason == Reason.PACKAGE_UNKNOWN
    else:
        assert result.variants[0].status == Status.PARTIAL
        assert Reason.PACKAGE_UNKNOWN in result.variants[0].allocations[0].reasons


def test_pack_count_from_different_sizes_is_not_mixed():
    left = offer(1, unit="bag", stock=qty("2", "bag"), packages=(Package("bag", qty("10")),))
    right = offer(2, unit="bag", stock=qty("2", "bag"), packages=(Package("bag", qty("25")),))
    result = run(order(need(amount="4", unit="bag")), (left, right))

    assert result.best_variant_id is None
    assert result.uncovered_items[0].purchased == qty("2", "bag")


def test_price_by_weight_can_cover_a_requested_pack_with_a_known_compatible_step():
    candidate = offer(1, sale_step=Decimal("10"), packages=(Package("bag", qty("25")),))
    result = best(run(order(need(amount="3", unit="bag")), (candidate,)))
    assert result.allocations[0].target.quantity == qty("100")
    assert result.surplus[0].surplus == qty("1", "bag")
    assert result.total == Decimal("100")


def test_unknown_sale_unit_is_reported_without_inventing_a_quantity():
    result = run(order(need()), (offer(1, sale_unit=None),))
    assert result.item_issues[0].reason == Reason.SALE_UNIT_UNKNOWN
    assert len(result.uncovered_items) == 1


def test_unknown_tariff_is_not_a_known_zero_even_if_goods_are_cheaper():
    cheap = offer(1, price=fixed("0.8"), deliveries=(route(tariff=Price()),))
    free = offer(2, deliveries=(route("0"),))
    result = run(order(need()), (cheap, free))
    zero, unknown = result.variants[:2]

    assert zero.id == result.best_variant_id
    assert zero.shipments[0].cost.amount == Decimal("0.00")
    assert unknown.status == Status.PARTIAL
    assert unknown.shipments[0].cost.amount is None
    assert unknown.total is None
    assert unknown.known_total == Decimal("80.00")
    assert Reason.DELIVERY_UNKNOWN in unknown.reasons


def test_missing_facts_make_a_variant_partial_independently_of_search_completeness():
    candidate = offer(1, deliveries=(route(tariff=Price()),))
    result = run(order(need()), (candidate,))
    assert result.search_complete
    assert result.best_variant_id is None
    assert result.variants[0].status == Status.PARTIAL

    known_zero = replace(candidate, deliveries=(route(tariff=fixed("0", "trip", vat=Vat.UNKNOWN)),))
    assert best(run(order(need()), (known_zero,))).shipments[0].cost.amount == Decimal("0")


@pytest.mark.parametrize("same_warehouse, second_scope, amount, free_coverage, cost, shipments", [
    (True, "main", "49", None, "20", 1),
    (True, "main", "50", None, "0", 1),
    (True, "main", "51", None, "0", 1),
    (False, "main", "51", None, "40", 2),
    (True, "separate", "51", None, "40", 2),
    (True, None, "51", None, "40", 2),
    (True, "main", "51", Eligibility.EXCLUDED, "20", 1),
])
def test_trip_charge_and_money_threshold_are_scoped(
    same_warehouse, second_scope, amount, free_coverage, cost, shipments,
):
    first_route = route("20", free_from=qty("100", "rub"), free_coverage=free_coverage)
    a = offer(1, supplier=1, warehouse="east", deliveries=(first_route,))
    b = offer(2, supplier=1, warehouse="east" if same_warehouse else "west",
              deliveries=(replace(first_route, scope_key=second_scope),))
    purchase = order(need(amount="50"), need(2, amount))
    variant = best(run(purchase, (a,), (b,)))

    assert len(variant.shipments) == shipments
    assert sum(shipment.cost.amount for shipment in variant.shipments) == Decimal(cost)
    assert variant.total == Decimal("50") + Decimal(amount) + Decimal(cost)


def test_unknown_zone_neither_applies_threshold_nor_confirms_route():
    option = route("10", coverage=Eligibility.CLARIFY, free_from=qty("1", "rub"))
    variant = run(order(need()), (offer(1, deliveries=(option,)),)).variants[0]
    assert variant.status == Status.PARTIAL
    assert variant.known_total == Decimal("100.00")
    assert variant.shipments[0].cost.amount is None
    assert not variant.shipments[0].free_delivery_applied
    assert Reason.ZONE_UNKNOWN in variant.reasons


def test_zero_shipping_minimum_and_known_lower_bound_are_distinct():
    option = route("10", minimum_order=qty("99", "rub"), free_from=qty("120", "rub"))
    a = offer(1, supplier=1, warehouse="east", deliveries=(option,))
    b = offer(2, supplier=1, warehouse="east", deliveries=(option,), price=Price())
    variant = run(order(need(), need(2, "10")), (a,), (b,)).variants[0]
    assert variant.shipments[0].cost.amount is None
    assert variant.shipments[0].cost.upper == Decimal("10")
    assert variant.known_total == Decimal("100")
    assert Reason.THRESHOLD_UNKNOWN in variant.reasons
    assert Reason.MIN_ORDER not in variant.reasons

    failed = run(order(need(amount="80")), (replace(a, stock=qty("80")),)).variants[0]
    assert failed.status == Status.PARTIAL and Reason.MIN_ORDER in failed.reasons


@pytest.mark.parametrize("minimum", [qty("125"), qty("125", "rub")])
def test_shipment_minimum_emits_nearest_purchasable_quantity_as_surplus(minimum):
    row = offer(1, unit="bag", packages=(Package("bag", qty("25")),),
                price=fixed("25", "bag"), deliveries=(route(minimum_order=minimum),))
    result = run(order(need()), (row,))
    variant = best(result)
    assert variant.coverage[0].purchased == qty("125")
    assert variant.surplus[0].surplus == qty("25")
    assert variant.total == Decimal("125.00")
    assert any(v.status == Status.PARTIAL and Reason.MIN_ORDER in v.reasons for v in result.variants)


def test_shared_shipment_minimum_can_use_extra_from_more_than_one_line():
    common = route(minimum_order=qty("110"))
    flour = offer(1, supplier=1, warehouse="east", stock=qty("53"), sale_step=Decimal(1), deliveries=(common,))
    sugar = offer(2, supplier=1, warehouse="east", stock=qty("58"), sale_step=Decimal(1), deliveries=(common,))
    result = run(order(need(amount="50"), need(2, "50")), (flour,), (sugar,))
    assert result.search_complete
    amounts = {tuple(row.quantity.value for row in v.allocations) for v in result.variants
               if v.status == Status.COMPLETE}
    assert amounts == {(Decimal("52"), Decimal("58")), (Decimal("53"), Decimal("57"))}


def test_minimum_can_require_an_extra_offer_on_the_same_route():
    common = route(minimum_order=qty("150"))
    candidates = tuple(
        offer(i, supplier=1, warehouse="east", unit="bag", stock=qty("1", "bag"),
              packages=(Package("bag", qty("100")),), deliveries=(common,))
        for i in (1, 2)
    )
    result = run(order(need()), candidates)
    chosen = best(result)
    assert result.search_complete
    assert len(chosen.shipments) == 1
    assert len(chosen.allocations) == 2
    assert chosen.surplus[0].surplus == qty("100")


def test_actual_scope_of_price_and_quotes_and_manual_external_delivery():
    flour = offer(1, unit="bag", packages=(Package("bag", qty("25")),),
                  price=Price(kind=PriceKind.ON_REQUEST), deliveries=(route(tariff=Price()),))
    purchase = order(need())
    initial = run(purchase, (flour,)).variants[0]
    row = ItemQuote(initial.allocations[0].target, fixed("50"))
    shipment = ShipmentQuote(initial.shipments[0].target, tariff=fixed("250", "trip"),
                             arrives_by=date(2026, 12, 5), method=Method.EXTERNAL)

    first = run(purchase, (flour,), item_quotes=(row,))
    assert first.best_variant_id is None
    assert first.variants[0].known_total == Decimal("5000.00")
    updated = best(run(purchase, (flour,), item_quotes=(row,), shipment_quotes=(shipment,)))
    assert updated.id == initial.id
    assert updated.total == Decimal("5250.00")
    assert updated.allocations[0].unit_price.basis == updated.shipments[0].tariff.basis == Basis.QUOTED
    assert updated.shipments[0].method == Method.EXTERNAL

    changes = (
        (replace(purchase, destination=Destination("ekb", "Новый адрес")), flour),
        (replace(purchase, items=(need(amount="125"),)), flour),
        (purchase, replace(flour, packages=(Package("bag", qty("20")),))),
    )
    for edited, candidate in changes:
        stale = run(edited, (candidate,), item_quotes=(row,), shipment_quotes=(shipment,))
        assert stale.best_variant_id is None
        assert stale.unmatched_quote_targets == (row.target, shipment.target)

    limited = run(changes[0][0], (flour,), max_states=1, item_quotes=(row,), shipment_quotes=(shipment,))
    assert limited.search_complete is False
    assert limited.unmatched_quote_targets == (row.target, shipment.target)


def test_three_items_go_from_partial_to_best_after_two_independent_answers():
    common = route("300")
    flour = offer(1, supplier=1, warehouse="east", price=fixed("64.20"), deliveries=(common,))
    sugar = offer(2, supplier=1, warehouse="east", price=fixed("50"), deliveries=(common,))
    eggs = offer(3, unit="piece", minimum=qty("500", "piece"), price=Price(),
                 deliveries=(route(tariff=Price()),))
    alternative = offer(4, unit="piece", supplier=1, warehouse="east", minimum=qty("500", "piece"),
                        price=fixed("9", "piece"), deliveries=(common,))
    purchase = order(need(), need(2, "50"), need(3, "500", "piece"))
    candidates = ((flour,), (sugar,), (eggs, alternative))
    before = run(purchase, *candidates)
    waiting = next(v for v in before.variants if v.status == Status.PARTIAL)
    assert best(before).total == Decimal("13720") and len(best(before).shipments) == 1
    assert waiting.known_total == Decimal("9220") and len(waiting.shipments) == 2
    assert waiting.total is None

    egg_line = next(row for row in waiting.allocations if row.target.offer_id == eggs.offer_id)
    unknown_trip = next(trip for trip in waiting.shipments if trip.id == egg_line.shipment_id)
    egg_price = ItemQuote(egg_line.target, fixed("8", "piece"))
    delivery = ShipmentQuote(unknown_trip.target, fixed("190", "trip"))

    one_answer = run(purchase, *candidates, item_quotes=(egg_price,))
    waiting = next(v for v in one_answer.variants if v.id == waiting.id)
    assert waiting.known_total == Decimal("13220") and waiting.total is None

    two_answers = run(purchase, *candidates, item_quotes=(egg_price,), shipment_quotes=(delivery,))
    assert best(two_answers).id == waiting.id
    assert best(two_answers).total == Decimal("13410")


def test_gross_price_rounded_to_kopecks_and_bounds_retained():
    a = offer(1, price=fixed("0.105", vat=Vat.EXCLUDED, vat_rate=Decimal("20")))
    b = offer(2, price=Price(kind=PriceKind.RANGE, amount=Decimal("0.10"), amount_to=Decimal("0.20"),
                            currency="RUB", unit="kg", vat=Vat.EXEMPT))
    c = offer(3, price=replace(b.price, kind=PriceKind.FROM, amount_to=None))
    result = run(order(need(amount="1")), (a, b, c))
    assert best(result).total == Decimal("0.13")
    outcomes = {v.allocations[0].target.offer_id: v for v in result.variants if len(v.allocations) == 1}
    assert outcomes[b.offer_id].known_total == Decimal("0")  # Known zero trip.
    assert outcomes[b.offer_id].lower_total == Decimal("0.10")
    assert outcomes[b.offer_id].upper_total == Decimal("0.20")
    assert outcomes[c.offer_id].lower_total == Decimal("0.10")
    assert outcomes[c.offer_id].upper_total is None


def test_rounding_at_final_component_preserves_nonterminating_price_conversion():
    candidate = offer(1, packages=(Package("bag", qty("3")),), price=fixed("0.015", "bag"))
    outcome = best(run(order(need(amount="1")), (candidate,)))
    assert outcome.total == Decimal("0.01")


def test_ranking_only_comparable_gross_totals_by_deadline_then_shipments():
    on_time = route(arrives_by=date(2026, 12, 5))
    late = route(arrives_by=date(2026, 12, 8))
    unknown = route()
    a = offer(1, supplier=1, warehouse="east", deliveries=(on_time,))
    b = offer(2, supplier=1, warehouse="east", deliveries=(on_time,))
    c = offer(3, price=fixed("0.10"), deliveries=(late,))
    d = offer(4, price=fixed("0.10"), deliveries=(unknown,))
    e = offer(5, price=fixed("0.05", vat=Vat.UNKNOWN), deliveries=(on_time,))
    f = offer(6, deliveries=(on_time,))
    purchase = order(need(amount="10"), need(2, "10"), deadline=date(2026, 12, 5))
    result = run(purchase, (a, c, d, e, f), (b,))

    winner = best(result)
    assert len(winner.shipments) == 1
    assert winner.total == Decimal("20")
    assert any(v.total == winner.total and len(v.shipments) == 2 for v in result.variants)
    assert {Reason.DEADLINE_UNKNOWN, Reason.DEADLINE_MISSED, Reason.VAT_UNKNOWN} <= {
        reason for variant in result.variants if variant.status == Status.PARTIAL for reason in variant.reasons
    }
    assert run(purchase, (f, e, d, c, a), (b,)) == result


@pytest.mark.parametrize("lead, expected", [
    (LeadTime(maximum=1, unit="day", starts_at="payment", ends_at="delivery"), None),
    (LeadTime(maximum=1, unit="day", starts_at="confirmation", ends_at="dispatch",
              starts_on=CALCULATED), None),
    (LeadTime(maximum=1, unit="business_day", starts_at="payment", ends_at="delivery",
              starts_on=CALCULATED), None),
    (LeadTime(maximum=1, unit="business_day", starts_at="payment", ends_at="delivery",
              starts_on=CALCULATED, working_weekdays=frozenset(range(5)),
              non_working_dates=frozenset({date(2026, 12, 7)})), date(2026, 12, 8)),
    (LeadTime(maximum=4, unit="hour", starts_at="payment", ends_at="delivery",
              starts_on=datetime(2026, 12, 4, 22)), date(2026, 12, 5)),
])
def test_deadline_requires_arrival_and_known_event_and_calendar(lead, expected):
    candidate = offer(1, deliveries=(route(lead_time=lead),))
    result = run(order(need(), deadline=date(2026, 12, 8)), (candidate,))
    assert result.variants[0].shipments[0].arrives_by == expected
    assert (result.best_variant_id is not None) == (expected is not None)


def test_unknown_stock_is_visible_but_known_stock_is_shared_across_rows():
    purchase = order(need(amount="50"), need(2, "50"))
    same = offer(1, stock=qty("60"))
    limited = run(purchase, (same,), (same,))
    assert limited.best_variant_id is None
    assert sum(row.quantity.value for row in limited.variants[0].allocations) == Decimal("60")
    assert limited.uncovered_items[0].purchased == qty("10")

    unconfirmed = replace(same, stock=None)
    result = best(run(purchase, (unconfirmed,), (unconfirmed,)))
    assert all(row.availability == Availability.UNKNOWN for row in result.allocations)
    assert Reason.AVAILABILITY_UNKNOWN in result.reasons


def test_optimizer_matches_independent_exhaustive_search_with_shared_trip_and_threshold():
    buys = order(need(amount="4"), need(2, "2", product_id=UUID(int=304)))
    common = route("10", free_from=qty("9", "rub"))
    rival = route("1", scope="rival")
    a = offer(1, price=fixed("1"), stock=qty("4"), sale_step=Decimal("1"), deliveries=(rival,))
    b = offer(2, supplier=2, warehouse="east", price=fixed("3"), stock=qty("3"), sale_step=Decimal("1"),
              deliveries=(common,))
    c = offer(3, price=fixed("2"), stock=qty("3"), minimum=qty("2"), sale_step=Decimal("2"))
    d = offer(4, supplier=2, warehouse="east", price=fixed("1"), deliveries=(common,))
    result = run(buys, (a, b, c), (d,), max_variants_per_group=30)

    expected = {}
    for qa, qb, qc in product(range(5), range(4), (0, 2)):
        if qa + qb + qc != 4:
            continue
        joint_goods = 3 * qb + 2
        total = qa + 2 * qc + joint_goods + (10 if joint_goods < 9 else 0) + bool(qa)
        expected[qa, qb, qc] = (total, 1 + bool(qa) + bool(qc))

    actual = {}
    for variant in result.variants:
        if variant.surplus:
            continue
        amounts = {row.target.offer_id: row.quantity.value for row in variant.allocations}
        actual[tuple(amounts.get(candidate.offer_id, 0) for candidate in (a, b, c))] = (
            variant.total, len(variant.shipments),
        )
    assert result.search_complete
    assert actual == expected
    assert (best(result).total, len(best(result).shipments)) == min(expected.values())
    assert best(result).total == Decimal("13")
    assert any(row.target.offer_id == b.offer_id for row in best(result).allocations)


def test_search_limit_and_sampling_are_distinct_from_confirmed_cost():
    purchase = order(need(amount="5"))
    candidates = tuple(offer(i, sale_step=Decimal("1")) for i in range(1, 4))
    limited = run(purchase, candidates, max_states=3)
    assert limited.states_visited == 3
    assert limited.search_complete is False
    assert best(limited).total == Decimal("5")
    assert run(purchase, candidates, max_variants_per_group=1).search_complete is True
    flexible = run(purchase, tuple(replace(candidate, sale_step=None) for candidate in candidates))
    assert flexible.search_complete is False


def test_exact_number_of_visited_states_can_still_be_exhaustive():
    purchase = order(need(amount="1"))
    candidates = (offer(1, sale_step=Decimal("1")),)
    ordinary = run(purchase, candidates)
    assert ordinary.search_complete
    assert run(purchase, candidates, max_states=ordinary.states_visited).search_complete
