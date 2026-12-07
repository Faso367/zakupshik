from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from goulash.application.catalog import Evidence
from goulash.domain.offers import PriceKind
from goulash.infrastructure.postgres import catalog_models as models
from goulash.infrastructure.postgres.purchase_catalog import PostgresPurchaseCatalog, PurchaseItemSuggestion


@pytest.fixture
def offers(db):
    flour = models.Category(name="Мука", normalized_name="мука")
    sugar = models.Category(name="Сахар", normalized_name="сахар")
    supplier = models.Company(name="Поставщик", publication_status="published")
    flour_product = models.SupplierProduct(company=supplier, name="Мука пшеничная")
    db.add(supplier)
    db.flush()
    draft = models.Company(name="Черновик")
    merged = models.Company(name="Дубль", publication_status="merged", merged_into_id=supplier.id)

    offers = {
        "east": models.Offer(category=flour, supplier_product=flour_product, warehouse="Восточный"),
        "west": models.Offer(category=flour, supplier_product=flour_product, warehouse="Западный"),
        "rye": models.Offer(
            category=flour, supplier_product=models.SupplierProduct(company=supplier, name="Мука ржаная"),
        ),
        "sugar": models.Offer(
            category=sugar, supplier_product=models.SupplierProduct(company=supplier, name="Сахар-песок"),
        ),
        "draft": models.Offer(
            category=flour, supplier_product=models.SupplierProduct(company=draft, name="Мука черновика"),
        ),
        "merged": models.Offer(
            category=flour, supplier_product=models.SupplierProduct(company=merged, name="Мука дубля"),
        ),
    }
    db.add_all(offers.values())
    db.commit()
    return offers


def test_offers_keep_every_published_warehouse_and_constrain_the_exact_product(db, offers):
    adapter = PostgresPurchaseCatalog(db)
    east, west, rye, sugar = (offers[name] for name in ("east", "west", "rye", "sugar"))

    category = adapter.offers(category_id=east.category_id)
    assert {row.offer.id for row in category} == {east.id, west.id, rye.id}
    exact = adapter.offers(category_id=east.category_id, supplier_product_id=east.supplier_product_id)
    assert {row.offer.warehouse: row.offer.id for row in exact} == {"Восточный": east.id, "Западный": west.id}
    assert {row.product.id for row in exact} == {east.supplier_product_id}
    for product_id in (
        sugar.supplier_product_id, offers["draft"].supplier_product_id, offers["merged"].supplier_product_id, uuid4(),
    ):
        assert adapter.offers(category_id=east.category_id, supplier_product_id=product_id) == ()


def test_current_facts_and_evidence_stay_with_their_offer_and_delivery_rule(db, offers):
    east, west = offers["east"], offers["west"]
    city = models.Territory(code="bz01-city", name="Екатеринбург", kind="city")
    db.add(city)
    db.flush()
    east_rule = models.DeliveryRule(offer=east, territory_id=city.id, method="supplier_delivery")
    west_rule = models.DeliveryRule(offer=west, territory_id=city.id, method="supplier_delivery")
    source = models.Source(
        code="bz01-test", adapter="fixture", kind="supplier", allowed_hosts=["example.test"], crawl_mode="disabled",
    )
    observed_at = datetime(2026, 12, 4, tzinfo=timezone.utc)
    url = "https://example.test/east"
    binding = models.SourceBinding(offer=east, source=source, current_url=url, last_success_at=observed_at)
    db.add_all([east_rule, west_rule, binding])
    db.flush()

    fixed_price = {"kind": "fixed", "amount": "64.20", "currency": "RUB", "unit": "kg"}
    price = models.Fact(offer=east, kind="price", value=fixed_price, last_confirmed_at=observed_at)
    coverage = models.Fact(offer=east, delivery_rule_id=east_rule.id, kind="delivery_coverage", value=True)
    tariff = models.Fact(
        offer=east, delivery_rule_id=east_rule.id, kind="delivery_tariff",
        value={"kind": "fixed", "amount": "0", "currency": "RUB", "unit": "trip"},
    )
    db.add_all([
        price, coverage, tariff,
        models.Fact(offer=east, kind="price", value={**fixed_price, "amount": "60"}, status="superseded"),
        models.Fact(offer=east, kind="minimum_order", value={"value": "250", "unit": "kg"}),
        models.Fact(offer=east, kind="package_weight", value={"value": "25", "unit": "kg"}),
        models.Fact(offer=west, kind="price", value=fixed_price, status="disputed"),
        models.Fact(offer=west, kind="package_weight", value={"value": "50", "unit": "kg"}, status="withdrawn"),
        models.Fact(offer=west, delivery_rule_id=west_rule.id, kind="delivery_coverage", value=True, status="withdrawn"),
    ])
    db.flush()
    for fact, quote in ((price, "64,20 ₽/кг"), (coverage, "Доставка в Екатеринбург"), (tariff, "0 ₽ за рейс")):
        db.add(models.FactEvidence(
            fact=fact, source_binding_id=binding.id, url=url, excerpt=quote,
            observed_at=observed_at, adapter_version="test",
        ))
    db.add(models.FactEvidence(
        fact=price, source_binding_id=binding.id, url=url, excerpt="Прежняя публикация",
        observed_at=observed_at - timedelta(days=1), adapter_version="test",
    ))
    db.commit()

    adapter = PostgresPurchaseCatalog(db)
    rows = {row.offer.warehouse: row.offer for row in adapter.offers(category_id=east.category_id)}
    known, unknown = rows["Восточный"], rows["Западный"]
    assert known.price.kind == PriceKind.FIXED
    assert known.price.amount == Decimal("64.20")
    assert known.price.evidence == Evidence(url, "64,20 ₽/кг", observed_at)
    assert known.minimum_order.value == Decimal("250")
    assert known.kg_per_bag == Decimal("25")
    (delivery,) = known.delivery_rules
    assert delivery.territory.code == "bz01-city"
    assert delivery.tariff.amount == Decimal("0")
    assert delivery.tariff.evidence == Evidence(url, "0 ₽ за рейс", observed_at)
    assert unknown.price.kind == PriceKind.UNKNOWN
    assert {fact.kind for fact in unknown.disputed} == {"price"}
    assert unknown.minimum_order is None
    assert unknown.kg_per_bag is None
    assert unknown.delivery_rules == ()


def test_contacts_include_phone_and_email_in_one_batch_and_only_for_public_companies(db, offers):
    supplier, draft, merged = (offers[name].supplier_product.company for name in ("east", "draft", "merged"))
    other = models.Company(name="Другой поставщик", publication_status="published")
    empty = models.Company(name="Без контактов", publication_status="published")
    now = datetime(2026, 12, 4, tzinfo=timezone.utc)
    db.add_all([
        models.Contact(
            company=supplier, kind="email", value="sales@example.test", source_url="https://example.test/old",
            observed_at=now - timedelta(days=1),
        ),
        models.Contact(
            company=supplier, kind="email", value="sales@example.test", source_url="https://example.test/new",
            observed_at=now,
        ),
        models.Contact(company=supplier, kind="phone", value="8 (343) 222-33-44"),
        models.Contact(company=supplier, kind="form", value="https://example.test/ask"),
        models.Contact(company=draft, kind="email", value="draft@example.test"),
        models.Contact(company=merged, kind="email", value="merged@example.test"),
        models.Contact(company=other, kind="phone", value="+7 (343) 333-44-55"),
        empty,
    ])
    db.commit()

    adapter = PostgresPurchaseCatalog(db)
    contacts = adapter.contacts_for_suppliers({supplier.id, draft.id, merged.id, other.id, empty.id, uuid4()})
    assert set(contacts) == {supplier.id, other.id}
    assert [(item.kind, item.href) for item in contacts[supplier.id]] == [
        ("email", "mailto:sales@example.test"), ("phone", "tel:+73432223344"),
    ]
    assert contacts[supplier.id][0].source_url == "https://example.test/new"
    assert [item.href for item in contacts[other.id]] == ["tel:+73433334455"]
    assert adapter.contacts_for_suppliers(set()) == {}


def test_suggestions_rank_direct_products_before_synonyms_and_keep_the_actual_category(db, offers):
    flour, sugar = (offers[name].category for name in ("east", "sugar"))
    supplier = offers["east"].supplier_product.company
    eggs = models.Category(name="Яйцо", normalized_name="яйцо")
    groceries = models.Category(name="Продукты питания", normalized_name="продукты питания")
    egg_product = models.SupplierProduct(company=supplier, name="Куриное яйцо пищевое")
    db.add_all([eggs, models.Offer(category=groceries, supplier_product=egg_product)])
    db.commit()

    adapter = PostgresPurchaseCatalog(db)
    product = PurchaseItemSuggestion(
        "product", flour.id, offers["east"].supplier_product_id, "Мука пшеничная", "Мука", supplier.name,
    )
    category = PurchaseItemSuggestion("category", flour.id, None, "Мука", "Мука", None)
    assert adapter.suggest_items("   ПШЕНИЧНАЯ  МУКА ") == (product, category)
    assert adapter.suggest_items("ПШЕНИЧНАЯ  МУКА", limit=1) == (product,)
    assert adapter.suggest_items("мука")[0] == category
    assert {item.product_id for item in adapter.suggest_items("мука")} == {
        None, product.product_id, offers["rye"].supplier_product_id,
    }
    assert adapter.suggest_items("сахар-песок")[0].product_id == offers["sugar"].supplier_product_id
    assert adapter.suggest_items("сахар-песок")[1].category_id == sugar.id
    assert set(adapter.suggest_items("яйца")) == {
        PurchaseItemSuggestion("category", eggs.id, None, "Яйцо", "Яйцо", None),
        PurchaseItemSuggestion(
            "product", groceries.id, egg_product.id, "Куриное яйцо пищевое", "Продукты питания", supplier.name,
        ),
    }
    assert adapter.suggest_items("   ") == adapter.suggest_items("нет такого товара") == ()
