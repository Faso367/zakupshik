"""I01: PostgreSQL migrations, catalog reads, and stable identity."""

import os
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from goulash.bootstrap import create_db_engine, database_url_from_env
from goulash.infrastructure.postgres.catalog_models import (
    Category,
    Company,
    CompanyIdentifier,
    Contact,
    DeliveryRule,
    Fact,
    FactEvidence,
    ManualCandidate,
    Offer,
    Source,
    SourceBinding,
    SourceBindingKey,
    SupplierProduct,
    Territory,
)
from goulash.infrastructure.postgres.catalog_store import CatalogStore, normalize_category_name


@pytest.fixture
def catalog_connection() -> Iterator[Connection]:
    if not os.environ.get("GOULASH_TEST_DATABASE_URL"):
        pytest.skip("GOULASH_TEST_DATABASE_URL is required for PostgreSQL integration tests")

    test_url = database_url_from_env("GOULASH_TEST_DATABASE_URL")
    if test_url.database == "goulash_stage":
        pytest.fail("Catalog integration tests require a test database")
    engine = create_db_engine(test_url)
    try:
        # Everything, including schema creation, is rolled back after each test.
        with engine.connect() as connection, connection.begin() as transaction:
            schema = f"catalog_{uuid4().hex}"
            connection.execute(sa.schema.CreateSchema(schema))
            connection.execute(sa.text(f'SET LOCAL search_path TO "{schema}"'))
            assert sa.inspect(connection).get_table_names(schema=schema) == []
            config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
            config.attributes["connection"] = connection
            revisions = ScriptDirectory.from_config(config)
            heads = revisions.get_heads()
            assert len(heads) == 1
            assert revisions.get_revision("0001").down_revision is None
            command.upgrade(config, "head")
            assert MigrationContext.configure(connection).get_current_heads() == tuple(heads)
            yield connection
            transaction.rollback()
    finally:
        engine.dispose()


@pytest.fixture
def session(catalog_connection: Connection) -> Iterator[Session]:
    with Session(catalog_connection, join_transaction_mode="create_savepoint") as db:
        yield db


def _category(name: str) -> Category:
    return Category(name=name, normalized_name=normalize_category_name(name))


def _source(code: str = "fixture") -> Source:
    return Source(
        code=code, adapter="fixture", kind="supplier", allowed_hosts=["supplier.example"], crawl_mode="card",
    )


def test_i01_reads_two_products_and_their_own_offers(
    session: Session, catalog_connection: Connection,
) -> None:
    store = CatalogStore(session)
    flour_category = _category("Мука")
    sugar_category = _category("Сахар")
    region = Territory(code="RU-SVE", name="Свердловская область", kind="region")
    city = Territory(code="RU-SVE-EKB", name="Екатеринбург", kind="city", parent=region)
    source = _source()
    store.add(flour_category, sugar_category, city, source)
    flour_category_id = flour_category.id

    east = Offer(category=flour_category, warehouse="Восточный")
    west = Offer(category=flour_category, warehouse="Западный")
    sugar = Offer(category=sugar_category)
    supplier = Company(
        name="Поставщик А", publication_status="published", verification_status="verified",
        products=[
            SupplierProduct(name="Мука пшеничная", offers=[east, west]),
            SupplierProduct(name="Сахар белый", offers=[sugar]),
        ],
        contacts=[Contact(kind="phone", value="+73430000000")],
        facts=[Fact(kind="office_address", value="Улица Ленина, 1"), Fact(kind="wholesale", value=True)],
    )
    store.add(supplier)
    binding = store.create_binding(
        SourceBinding(source=source, offer=east, current_url="https://supplier.example/flour"), "flour-east",
    )

    east_rule = DeliveryRule(offer=east, territory=city, method="supplier_delivery")
    west_rule = DeliveryRule(offer=west, territory=region, method="carrier")
    store.add(east_rule, west_rule)
    observed_at = datetime(2026, 12, 4, tzinfo=UTC)
    east_coverage = Fact(
        offer=east, delivery_rule_id=east_rule.id, kind="delivery_coverage", value=True,
        last_confirmed_at=observed_at,
        evidence=[
            FactEvidence(
                source_binding=binding, url=binding.current_url, excerpt="Доставка по Екатеринбургу",
                observed_at=observed_at, adapter_version="fixture/1",
            ),
        ],
    )
    store.add(
        east_coverage,
        Fact(offer=east, kind="minimum_order", value={"value": "250", "unit": "kg"}),
        Fact(offer=west, kind="minimum_order", value={"value": "1", "unit": "t", "value_kg": "1000"}),
        Fact(offer=east, kind="price", value={"kind": "fixed", "amount": "35.50", "currency": "RUB", "unit": "kg"}),
        Fact(offer=west, kind="price", value={"kind": "on_request"}),
        Fact(
            offer=east, delivery_rule_id=east_rule.id, kind="free_delivery_threshold",
            value={"kind": "money", "value": "20000", "unit": "rub", "currency": "RUB"},
        ),
    )
    supplier_id = supplier.id
    east_id, west_id, sugar_id = east.id, west.id, sugar.id
    session.commit()

    with Session(catalog_connection, join_transaction_mode="create_savepoint") as reader:
        public_catalog = CatalogStore(reader)
        card = public_catalog.get_company(supplier_id)
        assert card is not None
        products = {product.name: product for product in card.products}
        assert set(products) == {"Мука пшеничная", "Сахар белый"}
        assert {product.company_id for product in products.values()} == {supplier_id}
        assert {offer.id for offer in products["Мука пшеничная"].offers} == {east_id, west_id}
        assert [offer.id for offer in products["Сахар белый"].offers] == [sugar_id]

        assert [contact.value for contact in card.contacts] == ["+73430000000"]
        assert {fact.kind: fact.value for fact in card.facts} == {
            "office_address": "Улица Ленина, 1", "wholesale": True,
        }
        offers = {offer.id: offer for offer in public_catalog.list_offers(flour_category_id)}
        assert set(offers) == {east_id, west_id}
        assert {offer.delivery_rules[0].territory.code for offer in offers.values()} == {"RU-SVE-EKB", "RU-SVE"}
        assert [
            next(fact.value for fact in offers[offer_id].facts if fact.kind == "minimum_order")
            for offer_id in (east_id, west_id)
        ] == [{"value": "250", "unit": "kg"}, {"value": "1", "unit": "t", "value_kg": "1000"}]
        scope = {fact.kind: fact for fact in offers[east_id].delivery_rules[0].facts}
        assert scope["delivery_coverage"].evidence[0].observed_at == observed_at
        assert scope["delivery_coverage"].evidence[0].url == "https://supplier.example/flour"
        assert scope["free_delivery_threshold"].value["value"] == "20000"

    with pytest.raises(IntegrityError, match="fk") as missing_offer, session.begin_nested():
        store.add(DeliveryRule(offer_id=uuid4(), method="carrier"))
    assert missing_offer.value.orig.sqlstate == "23503"


def test_external_aliases_preserve_card_id_and_reject_collisions(session: Session) -> None:
    store = CatalogStore(session)
    source = _source()
    other_source = _source("another")
    company = Company(name="Старое название", publication_status="published")
    other_company = Company(name="Другая компания")
    store.add(source, other_source, company, other_company)
    old_url = "https://supplier.example/old"
    new_url = "https://supplier.example/new"
    binding = store.create_binding(SourceBinding(source=source, company=company, current_url=old_url), old_url)
    other_binding = store.create_binding(
        SourceBinding(source=source, company=other_company, current_url="https://supplier.example/another"),
        "another",
    )
    company.name = "Новое название"
    store.record_verified_url(binding.id, new_url, external_key=new_url)
    store.record_verified_url(binding.id, new_url, external_key=new_url)
    session.expire_all()

    assert store.get_company(company.id).name == "Новое название"
    assert store.get_binding(source.id, old_url).id == store.get_binding(source.id, new_url).id == binding.id
    assert binding.company_id == company.id
    assert binding.current_url == new_url
    assert binding.previous_urls == [old_url]
    assert store.get_binding(other_source.id, new_url) is None
    with pytest.raises(IntegrityError) as duplicate, session.begin_nested():
        store.record_verified_url(other_binding.id, new_url, external_key=new_url)
    assert duplicate.value.orig.sqlstate == "23505"
    assert other_binding.current_url == "https://supplier.example/another"
    with pytest.raises(IntegrityError) as foreign_source, session.begin_nested():
        store.add(SourceBindingKey(source_id=other_source.id, binding_id=binding.id, external_key=old_url))
    assert foreign_source.value.orig.diag.constraint_name == "fk_source_binding_keys_binding_source"

    store.add(CompanyIdentifier(kind="ru_inn", value="7707083893", company_id=company.id))
    assert store.get_company_identifier("ru_inn", "7707083893").company_id == company.id
    with pytest.raises(IntegrityError) as duplicate_identity, session.begin_nested():
        store.add(CompanyIdentifier(kind="ru_inn", value="7707083893", company_id=other_company.id))
    assert duplicate_identity.value.orig.sqlstate == "23505"


def test_manual_candidate_and_fact_constraints(session: Session) -> None:
    store = CatalogStore(session)
    category = _category("Мука  хлебная")
    placeholder = SupplierProduct()
    manual_offer = Offer(category=category, supplier_product=placeholder)
    other_offer = Offer(category=category, supplier_product=placeholder)
    company = Company(name="Кандидат", origin="manual", publication_status="published", products=[placeholder])
    store.add(company)
    candidate = ManualCandidate(offer_id=manual_offer.id, request_key="manual-1")
    rule = DeliveryRule(offer=manual_offer, method="pickup")
    store.add(candidate, rule, Fact(offer=manual_offer, kind="price", value={"kind": "on_request"}))
    assert store.get_company(company.id).verification_status == "unverified"
    assert placeholder.name is None
    assert store.list_offers(category.id) == sorted([manual_offer, other_offer], key=lambda offer: offer.id)
    assert session.get(ManualCandidate, candidate.id).offer_id == manual_offer.id

    with pytest.raises(IntegrityError), session.begin_nested():
        store.add(_category("  МУКА\N{NO-BREAK SPACE}ХЛЕБНАЯ  "))
    with pytest.raises(IntegrityError) as wrong_scope, session.begin_nested():
        store.add(Fact(offer=other_offer, delivery_rule_id=rule.id, kind="delivery_coverage", value=True))
    assert wrong_scope.value.orig.diag.constraint_name == "fk_facts_delivery_rule_offer"
    with pytest.raises(IntegrityError) as incomplete_price, session.begin_nested():
        store.add(Fact(offer=other_offer, kind="price", value={"kind": "fixed", "amount": "35.50"}))
    assert incomplete_price.value.orig.diag.constraint_name == "fact_price_value"
    with pytest.raises(IntegrityError) as duplicate_price, session.begin_nested():
        store.add(Fact(offer=manual_offer, kind="price", value={"kind": "unknown"}))
    assert duplicate_price.value.orig.diag.constraint_name == "uq_facts_offer_current"
