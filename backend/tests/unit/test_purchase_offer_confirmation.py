from dataclasses import replace
from datetime import date
from decimal import Decimal, localcontext
from uuid import UUID

import pytest

from goulash.application.purchase_offer_confirmation import (
    OfferConfirmation,
    apply_offer_confirmations,
    offer_confirmation_target,
)
from goulash.domain.eligibility import Eligibility
from goulash.domain.offers import PriceKind
from goulash.domain.purchase import calculate
from goulash.domain.purchase_types import (
    Basis,
    Candidate,
    Delivery,
    Destination,
    ItemIssue,
    ItemQuote,
    Method,
    Need,
    Order,
    Package,
    Price,
    Quantity,
    Reason,
    Vat,
)


def qty(value, unit="kg"):
    return Quantity(Decimal(value), unit)


def fixed(amount, unit, *, basis=Basis.CATALOG):
    return Price(kind=PriceKind.FIXED, amount=Decimal(amount), unit=unit, currency="RUB", vat=Vat.INCLUDED, basis=basis)


@pytest.fixture
def purchase():
    item = Need(UUID(int=1), UUID(int=2), qty("100"))
    order = Order(UUID(int=3), Destination("ekb", "Тестовый адрес"), (item,))
    candidate = Candidate(
        offer_id=UUID(int=4), supplier_id=UUID(int=5), product_id=UUID(int=6), category_id=item.category_id,
        warehouse_id="east", sale_unit=None, price=fixed("64.20", "kg"), minimum=qty("0"),
        deliveries=(Delivery(method=Method.SUPPLIER, coverage=Eligibility.MATCH, tariff=fixed("0", "trip")),),
    )
    return order, candidate


def confirmation(order, candidate, item=None, **changes):
    return OfferConfirmation(**({
        "target": offer_confirmation_target(order, item or order.items[0], candidate),
        "sale_unit": "bag",
        "sale_step": Decimal(1),
        "stock": Decimal(6),
        "packages": (Package("bag", qty("25")),),
    } | changes))


def run(order, candidates, **kwargs):
    return calculate(order, candidates, calculated_on=date(2026, 12, 5), **kwargs)


def test_sale_unit_confirmation_enables_allocation_without_mutating_the_catalog(purchase):
    order, source = purchase
    item = replace(order.items[0], quantity=qty("90"))
    order = replace(order, items=(item,))
    raw = {item.id: (source,)}
    assert run(order, raw).item_issues == (ItemIssue(item.id, Reason.SALE_UNIT_UNKNOWN, source.offer_id),)

    answer = confirmation(order, source, sale_step=Decimal(2))
    effective = apply_offer_confirmations(order, raw, (answer,))
    assert effective[item.id] == (replace(
        source, sale_unit="bag", sale_step=Decimal(2), stock=qty("6", "bag"), packages=answer.packages,
    ),)
    assert raw[item.id] == (source,)
    assert source.sale_unit is None and source.stock is None and source.packages == ()

    variant = run(order, effective).variants[0]
    assert variant.allocations[0].target.quantity == qty("4", "bag")
    assert variant.allocations[0].unit_price is source.price
    assert variant.allocations[0].cost.amount == Decimal("6420.00")
    assert variant.surplus[0].surplus == qty("10")


def test_equivalent_answers_share_one_physical_stock_across_rows(purchase):
    order, source = purchase
    first = replace(order.items[0], quantity=qty("75"))
    second = Need(UUID(int=10), first.category_id, qty("75000", "g"), source.product_id)
    order = replace(order, items=(first, second))
    raw = {first.id: (source,), second.id: (replace(source),)}
    answers = tuple(confirmation(order, source, item, stock=Decimal(5)) for item in order.items)
    effective = apply_offer_confirmations(order, raw, answers)

    assert effective[first.id][0] is effective[second.id][0]
    result = run(order, effective)
    assert result.best_variant_id is None
    assert result.uncovered_items
    assert result.variants
    for variant in result.variants:
        assert {row.target.item_id for row in variant.allocations} == {first.id, second.id}
        assert sum(row.target.quantity.value for row in variant.allocations) == 5


@pytest.mark.parametrize("conflict", ["missing", "stale", "stock", "minimum", "package", "step", "unit", "duplicate"])
def test_shared_offer_stays_unknown_when_rows_disagree(purchase, conflict):
    order, source = purchase
    first = order.items[0]
    second = replace(first, id=UUID(int=10))
    order = replace(order, items=(first, second))
    raw = {first.id: (source,), second.id: (source,)}
    left = confirmation(order, source, first)
    right = confirmation(order, source, second)
    match conflict:
        case "missing":
            answers = (left,)
        case "stale":
            answers = (left, replace(right, target=replace(right.target, requested=qty("125"))))
        case "stock":
            answers = (left, replace(right, stock=Decimal(5)))
        case "minimum":
            source = replace(source, minimum=None)
            raw = {first.id: (source,), second.id: (source,)}
            answers = (replace(left, minimum=Decimal(0)), replace(right, minimum=Decimal(5)))
        case "package":
            answers = (left, replace(right, packages=(Package("bag", qty("20")),)))
        case "step":
            answers = (left, replace(right, sale_step=Decimal(2)))
        case "unit":
            answers = (left, replace(right, sale_unit="kg"))
        case "duplicate":
            answers = (left, right, replace(right, stock=Decimal(5)))

    for supplied in (answers, tuple(reversed(answers))):
        effective = apply_offer_confirmations(order, raw, supplied)
        assert effective == raw
        assert run(order, effective).item_issues == tuple(
            ItemIssue(item.id, Reason.SALE_UNIT_UNKNOWN, source.offer_id) for item in order.items
        )


@pytest.mark.parametrize("changed", [
    "order", "address", "territory", "item", "quantity", "unit", "category", "selection",
    "product", "offer", "supplier", "warehouse", "catalog_package", "published_sale_unit",
])
def test_stale_confirmation_does_not_change_the_current_candidate(purchase, changed):
    order, source = purchase
    answer = confirmation(order, source)
    item = order.items[0]
    match changed:
        case "order":
            order = replace(order, id=UUID(int=30))
        case "address":
            order = replace(order, destination=replace(order.destination, address="Другой адрес"))
        case "territory":
            order = replace(order, destination=replace(order.destination, territory_code="other"))
        case "item":
            item = replace(item, id=UUID(int=31))
        case "quantity":
            item = replace(item, quantity=qty("125"))
        case "unit":
            item = replace(item, quantity=qty("100000", "g"))
        case "category":
            item = replace(item, category_id=UUID(int=32))
            source = replace(source, category_id=item.category_id)
        case "selection":
            item = replace(item, product_id=source.product_id)
        case "product" | "offer" | "supplier":
            source = replace(source, **{f"{changed}_id": UUID(int=33)})
        case "warehouse":
            source = replace(source, warehouse_id="west")
        case "catalog_package":
            source = replace(source, packages=(Package("bag", qty("25")),))
        case "published_sale_unit":
            source = replace(source, sale_unit="kg")

    order = replace(order, items=(item,))
    raw = {item.id: (source,)}
    assert apply_offer_confirmations(order, raw, (answer,)) == raw


def test_confirmed_zero_stock_is_kept_and_never_treated_as_unknown(purchase):
    order, source = purchase
    raw = {order.items[0].id: (source,)}
    answer = confirmation(order, source, stock=Decimal(0))
    effective = apply_offer_confirmations(order, raw, (answer, answer))
    assert effective[order.items[0].id][0].stock == qty("0", "bag")
    result = run(order, effective)
    assert not result.variants
    assert {issue.reason for issue in result.item_issues} == {Reason.INSUFFICIENT_STOCK}


def test_confirmed_minimum_distinguishes_zero_from_unknown_and_affects_calculation(purchase):
    order, source = purchase
    source = replace(source, minimum=None)
    item = order.items[0]
    raw = {item.id: (source,)}
    answer = confirmation(order, source)

    unknown = apply_offer_confirmations(order, raw, (answer,))
    assert unknown[item.id][0].minimum is None
    assert Reason.MINIMUM_UNKNOWN in run(order, unknown).variants[0].allocations[0].reasons

    zero = apply_offer_confirmations(order, raw, (replace(answer, minimum=Decimal(0)),))
    assert zero[item.id][0].minimum == qty("0", "bag")
    result = run(order, zero)
    assert result.best_variant_id is not None
    assert result.variants[0].allocations[0].target.quantity == qty("4", "bag")

    positive = apply_offer_confirmations(order, raw, (replace(answer, minimum=Decimal(5)),))
    result = run(order, positive)
    assert positive[item.id][0].minimum == qty("5", "bag")
    assert result.item_issues == (ItemIssue(item.id, Reason.MIN_ORDER, source.offer_id, qty("5", "bag")),)
    assert result.variants[0].allocations[0].target.quantity == qty("5", "bag")
    assert result.variants[0].surplus[0].surplus == qty("25")


def test_confirmed_minimum_must_agree_with_the_known_catalog_minimum(purchase):
    order, source = purchase
    source = replace(source, minimum=qty("100"))
    item = order.items[0]
    raw = {item.id: (source,)}
    answer = confirmation(order, source)

    effective = apply_offer_confirmations(order, raw, (replace(answer, minimum=Decimal(4)),))
    assert effective[item.id][0].sale_unit == "bag"
    assert effective[item.id][0].minimum is source.minimum
    for conflicting_minimum in (Decimal(0), Decimal(3), Decimal(5)):
        assert apply_offer_confirmations(order, raw, (replace(answer, minimum=conflicting_minimum),)) == raw
    assert apply_offer_confirmations(order, raw, (replace(answer, minimum=Decimal(4), packages=()),)) == raw


def test_zero_minimum_agrees_with_catalog_even_without_a_package_conversion(purchase):
    order, source = purchase
    item = replace(order.items[0], quantity=qty("4", "bag"))
    order = replace(order, items=(item,))
    raw = {item.id: (source,)}
    answer = confirmation(order, source, minimum=Decimal(0), packages=())
    effective = apply_offer_confirmations(order, raw, (answer,))

    assert effective[item.id][0].minimum == qty("0", "bag")
    row = run(order, effective).variants[0].allocations[0]
    assert Reason.PACKAGE_UNKNOWN in row.reasons
    assert Reason.MINIMUM_UNKNOWN not in row.reasons


def test_known_catalog_package_step_and_stock_are_preserved_on_a_compatible_answer(purchase):
    order, source = purchase
    source = replace(source, packages=(Package("bag", qty("25")),), sale_step=Decimal(2), stock=qty("150"))
    raw = {order.items[0].id: (source,)}
    answer = confirmation(order, source, sale_step=None, packages=())
    with localcontext(prec=1):
        effective = apply_offer_confirmations(order, raw, (answer,))
    assert effective[order.items[0].id][0] == replace(source, sale_unit="bag")
    for contradictory in (
        replace(answer, packages=(Package("bag", qty("10")),)),
        replace(answer, sale_step=Decimal(1)),
        replace(answer, stock=Decimal(7)),
    ):
        assert apply_offer_confirmations(order, raw, (contradictory,)) == raw


def test_stock_in_an_incompatible_unit_does_not_become_unbounded(purchase):
    order, source = purchase
    source = replace(source, stock=qty("10", "l"))
    raw = {order.items[0].id: (source,)}
    answer = confirmation(order, source, stock=None)
    assert apply_offer_confirmations(order, raw, (answer,)) == raw


def test_confirmed_sale_unit_does_not_fill_a_missing_price_unit(purchase):
    order, source = purchase
    source = replace(source, price=replace(source.price, unit=None))
    raw = {order.items[0].id: (source,)}
    effective = apply_offer_confirmations(order, raw, (confirmation(order, source),))
    result = run(order, effective)
    row = result.variants[0].allocations[0]
    assert row.unit_price is source.price
    assert row.unit_price.unit is None and row.cost.amount is None
    assert Reason.PRICE_UNIT_UNKNOWN in row.reasons
    assert result.best_variant_id is None


def test_existing_item_quote_only_changes_its_own_allocation(purchase):
    order, source = purchase
    first = order.items[0]
    second = replace(first, id=UUID(int=10), quantity=qty("50"))
    order = replace(order, items=(first, second))
    raw = {first.id: (source,), second.id: (source,)}
    answers = tuple(confirmation(order, source, item) for item in order.items)
    effective = apply_offer_confirmations(order, raw, answers)
    before = run(order, effective).variants[0]
    target = next(row.target for row in before.allocations if row.target.item_id == first.id)
    manual = fixed("70", "kg", basis=Basis.QUOTED)
    after = run(order, effective, item_quotes=(ItemQuote(target, price=manual),)).variants[0]
    prices = {row.target.item_id: row.unit_price for row in after.allocations}
    assert prices == {first.id: manual, second.id: source.price}
    assert effective[first.id][0].price is source.price
    assert after.total == Decimal("10210.00")


@pytest.mark.parametrize("invalid", [
    {"sale_unit": "rub"}, {"sale_step": Decimal("0")}, {"sale_step": Decimal("0.5")},
    {"sale_step": Decimal("Infinity")}, {"stock": Decimal("-1")}, {"stock": Decimal("NaN")},
    {"stock": Decimal("1.5")}, {"stock": 1},
    {"minimum": Decimal("-1")}, {"minimum": Decimal("NaN")}, {"minimum": Decimal("1.5")},
    {"packages": (Package("bag", qty("25")), Package("bag", qty("50")))},
])
def test_confirmation_rejects_invalid_terms(purchase, invalid):
    with pytest.raises(ValueError):
        confirmation(*purchase, **invalid)


def test_target_builder_rejects_wrong_item_product_or_known_sale_unit(purchase):
    order, source = purchase
    item = order.items[0]
    wrong_product = replace(item, product_id=UUID(int=30))
    with pytest.raises(ValueError):
        offer_confirmation_target(order, replace(item, quantity=qty("50")), source)
    with pytest.raises(ValueError):
        offer_confirmation_target(replace(order, items=(wrong_product,)), wrong_product, source)
    with pytest.raises(ValueError):
        offer_confirmation_target(order, item, replace(source, sale_unit="kg"))


def test_target_rejects_invalid_requested_quantity(purchase):
    order, source = purchase
    target = offer_confirmation_target(order, order.items[0], source)
    with pytest.raises(ValueError):
        replace(target, requested=qty("0"))
    with pytest.raises(ValueError):
        replace(target, requested=qty("1.5", "bag"))
