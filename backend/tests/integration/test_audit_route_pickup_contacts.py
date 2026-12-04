"""Backend audit regressions through FastAPI and migrated PostgreSQL."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from goulash.application.import_catalog import Binding, DeliveryObservation, Observation, Snapshot, SourceSpec
from goulash.infrastructure.postgres.catalog_models import Category, Contact, DeliveryRule, Fact, Territory
from goulash.infrastructure.postgres.source_store import SourceStore
from goulash.management.demo_buyers import provision

NOW = datetime(2026, 12, 4, 10, tzinfo=UTC)
SOURCE = SourceSpec("audit-routes", "test", ("routes.example",))
ANNA_PASSWORD = "Anna-audit-routes-test"
BORIS_PASSWORD = "Boris-audit-routes-test"


@pytest.fixture
def geography(test_engine):
    with Session(test_engine) as session, session.begin():
        region = Territory(code="sverdlovsk-oblast", name="Свердловская область", kind="region")
        ekb = Territory(code="ekaterinburg", name="Екатеринбург", kind="city", parent=region)
        pysk = Territory(code="pyshma", name="Верхняя Пышма", kind="city", parent=region)
        perm = Territory(code="perm", name="Пермь", kind="city")
        category = Category(name="Мука", normalized_name="мука")
        session.add_all((ekb, pysk, perm, category))
        session.flush()
        return str(category.id)


@pytest.fixture
def buyers(test_engine, app):
    with Session(test_engine) as session:
        provision(session, ANNA_PASSWORD, BORIS_PASSWORD)
    with TestClient(app) as anna, TestClient(app) as boris:
        anna_headers = _sign_in(anna, "anna", ANNA_PASSWORD)
        _sign_in(boris, "boris", BORIS_PASSWORD)
        yield anna, anna_headers, boris


def _sign_in(client, name, password):
    token = client.get("/api/session").json()["csrf_token"]
    response = client.post(
        "/api/session", json={"username": name, "password": password}, headers={"X-CSRF-Token": token},
    )
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrf_token"]}


def _candidate(client, headers, category_id, key, **fields):
    return client.post(
        "/api/candidates", json={"name": key, "category_id": category_id, **fields},
        headers={**headers, "Idempotency-Key": key},
    )


def _snapshot(key, *routes):
    url = f"https://routes.example/{key}"
    return Snapshot(
        Binding(SOURCE.code, key, url), url, NOW, "test/1", key, "Мука", "Мука", delivery=routes,
    )


def _route(zone, warehouse, *, minimum=None, threshold=None, excluded=False):
    facts = [Observation("delivery_coverage", True, "Указанная зона")]
    if minimum is not None:
        facts.append(Observation("minimum_order", {"value": str(minimum), "unit": "rub"}, "Минимум"))
    if threshold is not None:
        facts.append(Observation("free_delivery_threshold", {"value": str(threshold), "currency": "RUB"}, "Порог"))
    return DeliveryObservation(zone, tuple(facts), is_excluded=excluded, dispatch_location=warehouse)


def _search(client, category_id, **params):
    response = client.get("/api/suppliers", params={"category_id": category_id, **params})
    assert response.status_code == 200, response.text
    return {entry["supplier"]["id"]: entry for entry in response.json()["items"]}


def _card(client, supplier_id):
    response = client.get(f"/api/suppliers/{supplier_id}")
    assert response.status_code == 200, response.text
    card = response.json()
    return card["contact"], card["products"][0]["offers"][0]["offer"]


def test_scoped_exclusion_preserves_second_warehouse_and_import_keeps_general_scope(client, db, geography):
    first = _route("sverdlovsk-oblast", "Склад А")
    second = _route("sverdlovsk-oblast", "Склад Б")
    general = _route("pyshma", None, excluded=True)
    snapshot = _snapshot("Два склада", first, second, general)
    with db.begin():
        imported = SourceStore(db, SOURCE).persist(snapshot)
        parent = db.scalar(select(DeliveryRule.id).where(
            DeliveryRule.offer_id == imported.offer_id, DeliveryRule.dispatch_location == "Склад А",
        ))
        city = db.scalar(select(Territory.id).where(Territory.code == "ekaterinburg"))
        scoped = DeliveryRule(
            offer_id=imported.offer_id, territory_id=city, method="supplier_delivery",
            parent_rule_id=parent, is_excluded=True,
        )
        db.add(scoped)
        db.flush()
        db.add(Fact(
            offer_id=imported.offer_id, delivery_rule_id=scoped.id, kind="delivery_coverage",
            value=True, origin="manual",
        ))

    supplier_id = str(imported.company_id)
    item = _search(client, geography, territory_code="ekaterinburg", delivery="confirmed")[supplier_id]
    assert item["assessment"]["delivery"] == "confirmed"
    assert item["offer"]["delivery"]["dispatch_location"] == "Склад Б"
    assert item["offer"]["delivery"]["excluded_territory_codes"] == ["pyshma"]
    first_option, = item["offer"]["delivery_options"]
    assert first_option["dispatch_location"] == "Склад А"
    assert set(first_option["excluded_territory_codes"]) == {"ekaterinburg", "pyshma"}
    assert not _search(client, geography, territory_code="pyshma")

    with db.begin():
        SourceStore(db, SOURCE).persist(replace(
            snapshot, observed_at=NOW + timedelta(minutes=1),
            delivery=(*snapshot.delivery, _route("ekaterinburg", None, excluded=True)),
        ))
        exclusions = db.scalars(select(DeliveryRule.parent_rule_id).where(
            DeliveryRule.offer_id == imported.offer_id, DeliveryRule.territory_id == city,
            DeliveryRule.is_excluded,
        )).all()
        assert set(exclusions) == {None, parent}
    assert not _search(client, geography, territory_code="ekaterinburg")


def test_pickup_route_minimum_controls_search_and_comparison(client, db, geography, buyers):
    anna, headers, _ = buyers
    supplier_ids = []
    for key, carrier_minimum, pickup_minimum in (
        ("pickup-a", 900, 200), ("pickup-b", 700, 250), ("pickup-c", 100, 600),
    ):
        response = _candidate(
            anna, headers, geography, key,
            delivery={
                "method": "carrier", "territory_codes": ["ekaterinburg"],
                "pickup_available": True, "pickup_info": key,
            },
        )
        assert response.status_code == 201, response.text
        candidate = response.json()
        supplier_ids.append(candidate["supplier"]["id"])
        offer_id = UUID(candidate["offer"]["id"])
        with db.begin():
            routes = dict(db.execute(select(DeliveryRule.method, DeliveryRule.id).where(
                DeliveryRule.offer_id == offer_id,
            )).all())
            for method, kind, value in (
                ("carrier", "minimum_order", carrier_minimum), ("pickup", "pickup_minimum", pickup_minimum),
            ):
                db.add(Fact(
                    offer_id=offer_id, delivery_rule_id=routes[method], kind=kind, origin="manual",
                    value={"value": str(value), "unit": "kg"},
                ))

    first, second, third = supplier_ids
    query = {"territory_code": "ekaterinburg", "quantity": 500, "quantity_unit": "kg"}
    default = _search(client, geography, **query)
    assert set(default) == {third}
    assert default[third]["offer"]["delivery"]["method"] == "carrier"
    assert default[third]["offer"]["minimum_order"]["value"] == 100

    filtered = {**query, "delivery": "pickup"}
    results = _search(client, geography, **filtered)
    assert set(results) == {first, second}
    assert set(_search(client, geography, **filtered, max_minimum=225, minimum_unit="kg")) == {first}
    compare = anna.get("/api/me/selection/compare", params=filtered)
    assert compare.status_code == 200, compare.text
    assert compare.json()["can_compare"] is True
    groups = {group["supplier"]["id"]: group["items"][0] for group in compare.json()["groups"]}
    assert set(groups) == {first, second}
    for supplier_id, minimum in ((first, 200), (second, 250)):
        for item in (results[supplier_id], groups[supplier_id]):
            offer = item["offer"]
            assert offer["delivery"]["method"] == "pickup"
            assert offer["delivery"]["pickup"]["minimum_order"]["value"] == minimum
            assert offer["minimum_order"]["value"] == minimum
            assert item["assessment"] == {"result": "clarify", "minimum": "matches", "delivery": "unknown"}
            assert [option["method"] for option in offer["delivery_options"]] == ["carrier"]

    response = _candidate(anna, headers, geography, "pickup-only", delivery={"pickup_available": True})
    assert response.status_code == 201, response.text
    pickup_only = response.json()
    offer_id = UUID(pickup_only["offer"]["id"])
    with db.begin():
        rule_id = db.scalar(select(DeliveryRule.id).where(DeliveryRule.offer_id == offer_id))
        db.add(Fact(
            offer_id=offer_id, delivery_rule_id=rule_id, kind="pickup_minimum", origin="manual",
            value={"value": "150", "unit": "kg"},
        ))
    results = _search(client, geography, delivery="pickup", max_minimum=150, minimum_unit="kg")
    assert set(results) == {pickup_only["supplier"]["id"]}


def test_public_card_retains_text_contact_and_distinguishes_pickup_states(client, geography, buyers):
    anna, headers, boris = buyers
    supplier_ids = {}
    for state, delivery in (
        ("yes", {"pickup_available": True, "pickup_info": "Склад, Екатеринбург"}),
        ("no", {"pickup_available": False}),
        ("unknown", {}),
    ):
        response = _candidate(
            anna, headers, geography, state, delivery=delivery, contact={"kind": "text", "value": "Отдел закупок"},
        )
        assert response.status_code == 201, response.text
        candidate = response.json()
        assert candidate["offer"].get("pickup_available") is {"yes": True, "no": False, "unknown": None}[state]
        supplier_ids[state] = candidate["supplier"]["id"]

    for reader in (client, boris):
        for state, supplier_id in supplier_ids.items():
            contact, offer = _card(reader, supplier_id)
            assert contact == {"kind": "text", "value": "Отдел закупок", "href": None, "source_url": None}
            if state == "yes":
                assert offer["pickup_available"] is True
                assert offer["delivery"]["pickup"]["address"] == "Склад, Екатеринбург"
            elif state == "no":
                assert offer["pickup_available"] is False
                assert offer["delivery"] is None
            else:
                assert "pickup_available" not in offer
        assert set(_search(reader, geography, delivery="pickup")) == {supplier_ids["yes"]}


def test_phone_validation_and_dialable_extension(client, db, geography, buyers):
    anna, headers, _ = buyers
    for index, value in enumerate(("доб. 1", "123", "+7 343 123-45 доб. 678", "Вопросы: 12345678901")):
        response = _candidate(anna, headers, geography, f"invalid-{index}", contact={"kind": "phone", "value": value})
        assert response.status_code == 422, response.text
        assert response.json()["error"]["fields"] == [{"field": "value", "code": "invalid_phone"}]
    for key, value, href in (
        ("extension", "+7 (343) 234-56-78 доб. 9", "tel:+73432345678;ext=9"),
        ("domestic", "8 (800) 234-56-78", "tel:+78002345678"),
        ("international", "+44 20 7946 0958 ext. 004", "tel:+442079460958;ext=004"),
    ):
        response = _candidate(anna, headers, geography, key, contact={"kind": "phone", "value": value})
        assert response.status_code == 201, response.text
        contact, _ = _card(client, response.json()["supplier"]["id"])
        assert (contact["value"], contact["href"]) == (value, href)

    response = _candidate(anna, headers, geography, "legacy")
    assert response.status_code == 201, response.text
    supplier_id = response.json()["supplier"]["id"]
    with db.begin():
        db.add(Contact(company_id=UUID(supplier_id), kind="phone", value="доб. 1"))
    contact, _ = _card(client, supplier_id)
    assert (contact["value"], contact["href"]) == ("доб. 1", None)


def test_rub_ceiling_uses_only_applicable_routes_and_keeps_partial_coverage(client, db, geography):
    snapshots = (
        _snapshot("local", _route("ekaterinburg", "Город", minimum=8000, threshold=10000)),
        _snapshot("unknown", _route(None, "Зона не указана", minimum=8000, threshold=10000)),
        _snapshot("foreign", _route("perm", "Пермь", minimum=8000, threshold=10000)),
        _snapshot(
            "split", _route("ekaterinburg", "Минимум", minimum=8000, threshold=20000),
            _route("ekaterinburg", "Порог", minimum=13000, threshold=10000),
        ),
    )
    with db.begin():
        local, unknown, foreign, _ = (
            str(SourceStore(db, SOURCE).persist(snapshot).company_id) for snapshot in snapshots
        )
    ordinary = _search(client, geography, territory_code="ekaterinburg")
    assert foreign not in ordinary
    assert ordinary[unknown]["assessment"] == {"result": "clarify", "minimum": "not_requested", "delivery": "unknown"}

    ceilings = {"max_free_delivery": 10000, "max_minimum": 12000, "minimum_unit": "rub"}
    city = _search(client, geography, territory_code="ekaterinburg", **ceilings)
    assert set(city) == {local}
    assert city[local]["assessment"]["delivery"] == "confirmed"
    assert city[local]["offer"]["delivery"]["free_delivery_from"]["value"] == 10000
    assert city[local]["offer"]["minimum_order"]["unit"] == "rub"

    region = _search(client, geography, territory_code="sverdlovsk-oblast", **ceilings)
    assert set(region) == {local}
    assert region[local]["assessment"] == {"result": "clarify", "minimum": "not_requested", "delivery": "partial"}

    anywhere = _search(client, geography, territory_code="any", **ceilings)
    assert set(anywhere) == {local, unknown, foreign}
    assert anywhere[unknown]["offer"]["delivery"]["free_delivery_from"]["value"] == 10000
