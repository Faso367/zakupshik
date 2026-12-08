from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock, call
from uuid import uuid4

import pytest

from goulash.application import catalog
from goulash.application.import_catalog import (
    Binding, DeliveryObservation, Observation, ObservedContact, Snapshot, SourceSpec,
)
from goulash.application.purchase_candidates import load_purchase_candidates
from goulash.domain.eligibility import Eligibility, Territory
from goulash.domain.offers import PriceKind
from goulash.domain.purchase import calculate
from goulash.domain.purchase_types import Destination, ItemIssue, Method, Need, Order, Package, Quantity, Reason, Vat
from goulash.infrastructure.postgres.catalog_read import PostgresCatalogReader
from goulash.infrastructure.postgres.purchase_catalog import PostgresPurchaseCatalog
from goulash.infrastructure.postgres.source_store import SourceStore

OBSERVED = datetime(2026, 12, 4, 10, tzinfo=UTC)
URL = "https://purchase.example/flour"
EVIDENCE = catalog.Evidence(URL, "Опубликованные условия", OBSERVED)
REGION = Territory("sverdlovsk-oblast")
CITY = Territory("ekaterinburg", (REGION.code,))


def test_postgres_catalog_retains_offer_details_when_sale_unit_blocks_allocations(db):
    source = SourceSpec("purchase-candidates-test", "test", ("purchase.example",))
    with db.begin():
        imported = SourceStore(db, source).persist(Snapshot(
            Binding(source.code, "flour", URL), URL, OBSERVED, "test/1",
            "Поставщик", "Мука пшеничная", "Мука", warehouse="Восточный",
            facts=(
                Observation(
                    "price", {"kind": "range", "amount": "64.20", "amount_to": "70", "currency": "RUB", "unit": "kg"},
                    "64,20–70 ₽/кг",
                ),
                Observation("minimum_order", {"value": "2", "unit": "bag"}, "От двух мешков"),
                Observation("package_weight", {"value": "25", "unit": "kg"}, "Мешок 25 кг"),
            ),
            delivery=(
                DeliveryObservation(REGION.code, (
                    Observation("delivery_coverage", True, "Доставка по области"),
                    Observation(
                        "delivery_tariff", {"kind": "fixed", "amount": "0", "currency": "RUB", "unit": "trip"},
                        "0 ₽ за рейс",
                    ),
                    Observation("minimum_order", {"value": "2000", "unit": "rub"}, "От 2000 ₽"),
                    Observation(
                        "free_delivery_threshold",
                        {"value": "3000", "currency": "RUB", "caveat": "Для постоянных клиентов"}, "При условии",
                    ),
                    Observation(
                        "delivery_lead_time", {"maximum": 24, "unit": "hour", "starts_at": "payment",
                                               "ends_at": "delivery"}, "До 24 часов после оплаты",
                    ),
                ), dispatch_location="Восточный"),
                DeliveryObservation(CITY.code, (
                    Observation("delivery_coverage", True, "Доставка по городу"),
                    Observation("delivery_tariff", {"kind": "on_request"}, "Цена по согласованию"),
                ), method="carrier"),
                DeliveryObservation(None, (
                    Observation("pickup_address", "Тестовый пункт выдачи", "Пункт самовывоза"),
                    Observation("pickup_minimum", {"value": "1", "unit": "bag"}, "От мешка"),
                ), method="pickup"),
            ),
            contacts=(
                ObservedContact("phone", "8 (343) 222-33-44"), ObservedContact("email", "sales@purchase.example"),
            ),
        ))
    postgres = PostgresPurchaseCatalog(db)
    (category,) = (item for item in postgres.suggest_items("мука") if item.kind == "category")
    territory = PostgresCatalogReader(db).territory(CITY.code)
    reader = Mock(wraps=postgres)
    need = Need(uuid4(), category.category_id, Quantity(Decimal("100"), "kg"))
    exact = replace(need, id=uuid4(), product_id=imported.supplier_product_id)
    repeated = replace(need, id=uuid4())
    order = Order(uuid4(), Destination(CITY.code), (need, exact, repeated), needed_by=date(2026, 12, 7))

    result = load_purchase_candidates(reader, order, territory=territory)

    (candidate,) = result.candidates_by_item[need.id]
    assert result.candidates_by_item[exact.id] == result.candidates_by_item[repeated.id] == (candidate,)
    assert reader.offers.call_args_list == [
        call(category_id=category.category_id, supplier_product_id=None),
        call(category_id=category.category_id, supplier_product_id=imported.supplier_product_id),
    ]
    reader.contacts_for_suppliers.assert_called_once_with({imported.company_id})
    assert (candidate.offer_id, candidate.supplier_id, candidate.product_id, candidate.category_id) == (
        imported.offer_id, imported.company_id, imported.supplier_product_id, category.category_id,
    )
    assert result.offers_by_id[candidate.offer_id].offer.warehouse == "Восточный"
    assert candidate.warehouse_id is not None
    assert candidate.stock is candidate.sale_unit is candidate.sale_step is None
    assert candidate.minimum == Quantity(Decimal("2"), "bag")
    assert candidate.packages == (Package("bag", Quantity(Decimal("25"), "kg")),)
    assert candidate.price.kind == PriceKind.RANGE
    assert (candidate.price.amount, candidate.price.amount_to, candidate.price.currency, candidate.price.unit) == (
        Decimal("64.20"), Decimal("70"), "RUB", "kg",
    )
    assert candidate.price.vat == Vat.UNKNOWN
    assert candidate.price.evidence == URL and candidate.price.observed_on == OBSERVED.date()
    assert [contact.href for contact in result.contacts_by_supplier[candidate.supplier_id]] == [
        "mailto:sales@purchase.example", "tel:+73432223344",
    ]

    deliveries = {option.method: option for option in candidate.deliveries}
    supplier, carrier, pickup = (deliveries[method] for method in (Method.SUPPLIER, Method.EXTERNAL, Method.PICKUP))
    assert supplier.coverage == carrier.coverage == Eligibility.MATCH
    assert supplier.tariff.kind == PriceKind.FIXED
    assert supplier.tariff.amount == Decimal("0")
    assert supplier.tariff.unit == "trip" and supplier.tariff.vat == Vat.UNKNOWN
    assert supplier.minimum_order == Quantity(Decimal("2000"), "rub")
    assert supplier.free_from == Quantity(Decimal("3000"), "rub")
    assert supplier.free_coverage == Eligibility.CLARIFY
    assert carrier.tariff.kind == PriceKind.ON_REQUEST and carrier.tariff.amount is None
    assert pickup.coverage == Eligibility.CLARIFY and pickup.tariff.kind == PriceKind.UNKNOWN
    assert pickup.minimum_order == Quantity(Decimal("1"), "bag")
    assert all(option.scope_key is option.arrives_by is option.distance_km is None for option in deliveries.values())
    assert supplier.lead_time is None
    rules = result.delivery_rules_by_offer[candidate.offer_id]
    assert rules[pickup.option_key].pickup["address"] == "Тестовый пункт выдачи"
    assert rules[supplier.option_key].lead_time["start"] == "payment"

    calculation = calculate(order, result.candidates_by_item, calculated_on=OBSERVED.date())
    assert calculation.variants == ()
    assert calculation.best_variant_id is None
    assert calculation.item_issues == tuple(
        ItemIssue(item.id, Reason.SALE_UNIT_UNKNOWN, imported.offer_id) for item in order.items
    )
    for issue in calculation.item_issues:
        row = result.offers_by_id[issue.offer_id]
        assert row.supplier.name == "Поставщик"
        assert row.offer.warehouse == "Восточный"
        assert {contact.kind for contact in result.contacts_by_supplier[row.supplier.id]} == {"email", "phone"}


def _read_options(*rules, territory=CITY, pickup_available=None, price=None):
    supplier = catalog.Supplier(uuid4(), "Поставщик", "verified", None, URL, OBSERVED, False)
    product = catalog.Product(uuid4(), supplier.id, uuid4(), "Мука")
    offer = catalog.Offer(
        uuid4(), product.id, "Название", None, price or catalog.OfferPrice(PriceKind.UNKNOWN),
        catalog.Documents(catalog.DocumentKind.UNKNOWN),
        delivery_rules=rules, work_areas=(REGION,), pickup_available=pickup_available,
    )
    row = catalog.OfferRow(supplier, product, offer, None, 0)
    reader = Mock(spec=PostgresPurchaseCatalog)
    reader.offers.return_value = (row,)
    reader.contacts_for_suppliers.return_value = {}
    need = Need(uuid4(), product.category_id, Quantity(Decimal("100"), "kg"))
    order = Order(uuid4(), Destination(territory.code if territory else None), (need,))
    result = load_purchase_candidates(reader, order, territory=territory)
    return result.candidates_by_item[need.id][0]


@pytest.mark.parametrize(("rule", "territory", "expected"), [
    (catalog.Delivery("supplier", REGION, (), EVIDENCE), None, Eligibility.CLARIFY),
    (catalog.Delivery("supplier", REGION, (), catalog.ManualEvidence(None), origin="manual"),
     CITY, Eligibility.CLARIFY),
    (catalog.Delivery("supplier", REGION, (), catalog.ManualEvidence(None), origin="manual"),
     Territory("perm"), Eligibility.CLARIFY),
    (catalog.Delivery("supplier", REGION, (), EVIDENCE, address_exceptions=("Промзона",)),
     CITY, Eligibility.CLARIFY),
    (catalog.Delivery("supplier", REGION, (), EVIDENCE), Territory("perm"), Eligibility.EXCLUDED),
    (catalog.Delivery("supplier", REGION, (CITY,), EVIDENCE), CITY, Eligibility.EXCLUDED),
    (catalog.Delivery("supplier", CITY, (), EVIDENCE, zone_excluded=True), CITY, Eligibility.EXCLUDED),
    (catalog.Delivery("supplier", CITY, (), EVIDENCE, zone_excluded=True), Territory("perm"), None),
])
def test_purchase_zone_requires_applicable_evidence(rule, territory, expected):
    options = _read_options(rule, territory=territory).deliveries
    assert tuple(option.coverage for option in options) == ((expected,) if expected is not None else ())


def test_purchase_keeps_distinct_options_without_a_grouping_key_or_inferred_route():
    rule = catalog.Delivery("supplier", REGION, (), EVIDENCE, dispatch_location="Название")
    from_price = catalog.Tariff(PriceKind.FROM, Decimal("200"), None, "RUB", "km", EVIDENCE)
    paid = replace(rule, tariff=from_price)
    first = _read_options(rule, paid, rule).deliveries
    refreshed = replace(rule, evidence=replace(EVIDENCE, observed_at=OBSERVED + timedelta(days=1)))
    second = _read_options(paid, refreshed).deliveries
    assert len(first) == len(second) == 2
    assert {option.option_key for option in first} == {option.option_key for option in second}
    assert all(option.scope_key is None for option in first)
    tariff = next(option.tariff for option in first if option.tariff.kind == PriceKind.FROM)
    assert (tariff.amount, tariff.unit) == (Decimal("200"), "km")
    assert _read_options(pickup_available=False).deliveries == ()
    (pickup,) = _read_options(pickup_available=True).deliveries
    assert pickup.method == Method.PICKUP and pickup.coverage == Eligibility.CLARIFY


def test_invalid_catalog_range_preserves_the_source_without_a_cost_bound():
    price = catalog.OfferPrice(
        PriceKind.RANGE, Decimal("70"), "RUB", "kg", Decimal("64.20"), EVIDENCE,
    )
    invalid = _read_options(price=price).price
    assert invalid.kind == PriceKind.UNKNOWN
    assert invalid.amount is invalid.amount_to is None
    assert invalid.evidence == URL
