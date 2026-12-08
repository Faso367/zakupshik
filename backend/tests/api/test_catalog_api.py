"""Public catalog requests through the app factory and a migrated PostgreSQL."""

from datetime import datetime
from pathlib import Path
from runpy import run_path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.orm import Session
from sqlalchemy.exc import OperationalError

from goulash.application.merge import merge_companies
from goulash.infrastructure.postgres import catalog_models as db
from goulash.infrastructure.postgres.comments import public_comments
from goulash.infrastructure.postgres.merge import PostgresCompanyMerge
from goulash.main import create_app
from goulash.management.demo_buyers import provision

EXAMPLES = Path(__file__).resolve().parents[3] / "contracts" / "examples" / "verify.py"
CONTRACT = run_path(str(EXAMPLES))
B01 = CONTRACT["expand"](CONTRACT["DOCUMENTS"]["fixtures"], "fixtures")


@pytest.fixture
def b01_catalog(test_engine):
    with Session(test_engine) as session:
        category = {}
        for value in B01["categories"].values():
            category[value["id"]] = db.Category(id=UUID(value["id"]), name=value["name"], normalized_name=value["name"].casefold())
        session.add_all(category.values())
        ekb = db.Territory(code="ekaterinburg", name="Екатеринбург", kind="city")
        chel = db.Territory(code="chelyabinsk", name="Челябинск", kind="city")
        territories = {"ekaterinburg": ekb, "chelyabinsk": chel}
        session.add_all(territories.values())
        source = db.Source(code="b01", adapter="contract", kind="supplier", allowed_hosts=["a.example", "b.example"], crawl_mode="card")
        session.add(source)

        companies = {}
        for value in B01["suppliers"].values():
            companies[value["id"]] = db.Company(
                id=UUID(value["id"]), name=value["name"], publication_status="published", verification_status="verified",
            )
        products = {
            value["id"]: db.SupplierProduct(id=UUID(value["id"]), name=value["name"], company=companies[value["supplier_id"]])
            for value in B01["products"].values()
        }
        session.add_all(products.values())
        session.flush()

        bindings = {}
        for supplier in B01["suppliers"].values():
            current_url = supplier["source_url"]
            checked_at = datetime.fromisoformat(supplier["updated_at"])
            binding = db.SourceBinding(
                source=source, company=companies[supplier["id"]], current_url=current_url,
                last_success_at=checked_at,
            )
            session.add(binding)
            bindings[supplier["id"]] = binding

        products_by_id = {value["id"]: value for value in B01["products"].values()}
        for value in B01["offers"].values():
            product = products_by_id[value["supplier_product_id"]]
            offer = db.Offer(
                id=UUID(value["id"]), warehouse=value["warehouse"], supplier_product=products[product["id"]],
                category=category[product["category_id"]],
            )
            binding = bindings[product["supplier_id"]]
            session.add(offer)
            session.flush()
            if minimum := value["minimum_order"]:
                _fact(session, binding, "minimum_order", {"value": str(minimum["value"]), "unit": minimum["unit"]}, minimum["evidence"], offer=offer)
                if minimum.get("kg_per_bag"):
                    _fact(session, binding, "package_weight", {"value": str(minimum["kg_per_bag"]), "unit": "kg"}, minimum["evidence"], offer=offer)
            if value["price"]["kind"] != "unknown":
                price = value["price"].copy()
                evidence = price.pop("evidence")
                if price["kind"] == "fixed":
                    price["amount"] = str(price["amount"])
                _fact(session, binding, "price", price, evidence, offer=offer)
            if value["documents"]["kind"] != "unknown":
                documents = value["documents"].copy()
                evidence = documents.pop("evidence")
                _fact(session, binding, "documents", documents, evidence, offer=offer)
            if delivery := value["delivery"]:
                for code in delivery["territory_codes"] + delivery["excluded_territory_codes"]:
                    rule = db.DeliveryRule(
                        offer=offer, territory=territories[code], method="supplier_delivery",
                        is_excluded=code in delivery["excluded_territory_codes"],
                    )
                    session.add(rule)
                    session.flush()
                    _fact(session, binding, "delivery_coverage", True, delivery["evidence"], offer=offer, delivery_rule_id=rule.id)
                    if threshold := delivery["free_delivery_from"]:
                        _fact(
                            session, binding, "free_delivery_threshold",
                            {"value": str(threshold["value"]), "currency": threshold["unit"], "caveat": threshold["qualification"]},
                            threshold["evidence"], offer=offer, delivery_rule_id=rule.id,
                        )
                    if tariff := delivery["tariff"]:
                        _fact(
                            session, binding, "delivery_tariff",
                            {key: value for key, value in tariff.items() if key != "evidence"},
                            tariff["evidence"], offer=offer, delivery_rule_id=rule.id,
                        )
                    if schedule := delivery["schedule"]:
                        _fact(session, binding, "delivery_schedule", {"days_per_week": schedule["days_per_week"]}, schedule["evidence"], offer=offer, delivery_rule_id=rule.id)
                    if lead := delivery["lead_time"]:
                        _fact(
                            session, binding, "delivery_lead_time",
                            {"maximum": lead["max"], "unit": lead["unit"], "starts_at": lead["start"], "ends_at": lead["end"]},
                            lead["evidence"], offer=offer, delivery_rule_id=rule.id,
                        )

        a_id = B01["suppliers"]["a"]["id"]
        b_id = B01["suppliers"]["b"]["id"]
        contact = B01["contact_a"]
        session.add(db.Contact(company=companies[a_id], kind=contact["kind"], value=contact["value"], source_url=contact["source_url"]))
        _fact(session, bindings[b_id], "office_address", "Екатеринбург, ул. Примерная, 2", B01["evidence"]["b_office"], company=companies[b_id])
        session.execute(public_comments.insert().values(
            id=uuid4(), supplier_id=UUID(a_id), text=B01["comment"]["text"],
            submission_key="b01", rate_actor="test", created_at=datetime.fromisoformat(B01["comment"]["created_at"]),
        ))
        session.commit()


def _fact(session, binding, kind, value, evidence, **subject):
    session.add(db.Fact(
        kind=kind, value=value,
        evidence=[db.FactEvidence(
            source_binding=binding, url=evidence["url"], excerpt=evidence["quote"],
            observed_at=datetime.fromisoformat(evidence["observed_at"]), adapter_version="contract/1",
        )],
        **subject,
    ))


@pytest.mark.parametrize("name", [
    name for name in CONTRACT["DOCUMENTS"]["catalog"] if name != "read-failed"
])
def test_b01_catalog_http(name, b01_catalog, client):
    example = CONTRACT["example"]("catalog", name)
    request = example["request"]
    response = client.get(request["path"], params=request.get("query"))
    assert response.status_code == example["response"]["status"]
    assert response.json() == example["response"]["body"]


def test_direct_contacts_in_search_and_supplier_card(b01_catalog, test_engine, client):
    supplier_id = B01["suppliers"]["a"]["id"]
    with Session(test_engine) as session, session.begin():
        for number in ("+7 (343) 000-00-01", "+7 343 000 00 01"):
            session.add(db.Contact(company_id=UUID(supplier_id), kind="phone", value=number))

    search = client.get("/api/suppliers", params={"category_id": B01["categories"]["flour"]["id"]})
    search.raise_for_status()
    item = next(row for row in search.json()["items"] if row["supplier"]["id"] == supplier_id)
    response = client.get(f"/api/suppliers/{supplier_id}")
    response.raise_for_status()
    card = response.json()
    assert item["supplier"]["direct_contacts"] == card["supplier"]["direct_contacts"]
    assert [entry["href"] for entry in card["supplier"]["direct_contacts"]] == [
        B01["contact_a"]["href"], "tel:+73430000001",
    ]
    assert card["contact"] == item["contact"] == B01["contact_a"]


def test_catalog_read_exception_has_a_distinct_contract(b01_catalog, test_engine, client):
    def fail_read(*args):
        raise OperationalError("SELECT", {}, Exception("simulated database failure"))

    example = CONTRACT["example"]("catalog", "read-failed")
    request = example["request"]
    event.listen(test_engine, "before_cursor_execute", fail_read)
    try:
        response = client.get(request["path"], params=request["query"])
    finally:
        event.remove(test_engine, "before_cursor_execute", fail_read)
    assert response.status_code == example["response"]["status"]
    assert response.json() == example["response"]["body"]


@pytest.mark.parametrize(("extra_query", "assessment", "count"), [
    ({"territory_code": "any"}, {"result": "eligible", "minimum": "not_requested", "delivery": "not_requested"}, 2),
    ({"territory_code": "ekaterinburg", "confirmed_delivery": True, "max_price": 65, "documents": "linked",
      "max_free_delivery": 20000, "work_area_code": "ekaterinburg", "has_comments": True,
      "max_minimum": 0.5, "minimum_unit": "t"},
     {"result": "eligible", "minimum": "not_requested", "delivery": "confirmed"}, 1),
])
def test_catalog_shared_filters(extra_query, assessment, count, b01_catalog, client):
    response = client.get("/api/suppliers", params={
        "category_id": B01["categories"]["flour"]["id"], **extra_query,
    })
    assert response.status_code == 200
    assert len(response.json()["items"]) == count
    assert response.json()["items"][0]["assessment"] == assessment


def test_catalog_guest_access_and_openapi(client):
    response = client.get("/api/suppliers", params={
        "category_id": B01["categories"]["flour"]["id"],
        "contact_status": "not_contacted",
    })
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "buyer_required"
    schema = client.get("/api/openapi.json").json()
    assert {"200", "401", "422", "503"} == set(schema["paths"]["/api/suppliers"]["get"]["responses"])
    assert schema["components"]["schemas"]["Result"]["enum"] == ["eligible", "clarify", "ineligible"]


def test_old_supplier_url_redirects_after_merge(b01_catalog, test_engine, client):
    canonical = B01["suppliers"]["a"]["id"]
    previous = B01["suppliers"]["b"]["id"]
    with Session(test_engine) as session, session.begin():
        result = merge_companies(PostgresCompanyMerge(session), UUID(canonical), UUID(previous))
        assert result.previous_company_id == UUID(previous)
        assert result.moved_products == 1

    query = {"territory_code": "ekaterinburg", "quantity": 500, "quantity_unit": "kg"}
    old_url = f"/api/suppliers/{previous}"
    redirect = client.get(old_url, params=query, follow_redirects=False)
    assert redirect.status_code == 308
    assert redirect.next_request.url.path == f"/api/suppliers/{canonical}"
    assert dict(redirect.next_request.url.params) == {key: str(value) for key, value in query.items()}
    response = client.get(old_url, params=query, follow_redirects=True)
    assert response.status_code == 200
    assert response.json()["supplier"]["id"] == canonical
    assert B01["products"]["b_flour"]["id"] in {
        item["product"]["id"] for item in response.json()["products"]
    }
    search = client.get("/api/suppliers", params={"category_id": B01["categories"]["flour"]["id"]})
    assert [item["supplier"]["id"] for item in search.json()["items"]] == [canonical]


def _sign_in(client, name, password):
    guest = client.get("/api/session").json()
    response = client.post(
        "/api/session",
        json={"username": name, "password": password},
        headers={"X-CSRF-Token": guest["csrf_token"]},
    )
    assert response.status_code == 200
    return {"X-CSRF-Token": response.json()["csrf_token"]}


def test_public_catalog_isolated_for_guest_and_two_buyers(b01_catalog, test_engine, client):
    supplier_id = B01["suppliers"]["a"]["id"]
    product_id = B01["products"]["a_flour"]["id"]
    offer_id = B01["offers"]["a_east"]["id"]
    category_id = B01["categories"]["flour"]["id"]
    anna_password = "Anna-catalog-test-password"
    boris_password = "Boris-catalog-test-password"
    with Session(test_engine) as session:
        provision(session, anna_password, boris_password)

    with TestClient(create_app(engine=test_engine)) as anna, TestClient(create_app(engine=test_engine)) as boris:
        anna_headers = _sign_in(anna, "anna", anna_password)
        boris_headers = _sign_in(boris, "boris", boris_password)
        status_path = f"/api/supplier-products/{product_id}/contact-status"
        assert anna.put(status_path, json={"status": "in_contact"}, headers=anna_headers).status_code == 200
        assert boris.put(status_path, json={"status": "no_response"}, headers=boris_headers).status_code == 200
        assert anna.put(f"/api/me/selection/items/{offer_id}", headers=anna_headers).status_code == 200

        for reader, expected_status, expected_selection in (
            (client, None, None), (anna, "in_contact", True), (boris, "no_response", False),
        ):
            results = reader.get("/api/suppliers", params={
                "category_id": category_id, "territory_code": "ekaterinburg",
            })
            assert results.status_code == 200
            assert results.headers["Cache-Control"] == "no-store"
            row = results.json()["items"][0]
            assert row["contact_status"] == expected_status
            assert row["selected"] is expected_selection
            assert row["supplier"]["updated_at"] == B01["suppliers"]["a"]["updated_at"]

            response = reader.get(f"/api/suppliers/{supplier_id}")
            assert response.headers["Cache-Control"] == "no-store"
            product = next(item for item in response.json()["products"] if item["product"]["id"] == product_id)
            assert product["contact_status"] == expected_status
            assert next(item["selected"] for item in product["offers"] if item["offer"]["id"] == offer_id) is expected_selection


def test_manual_candidate_without_territory_and_delivery_filters(b01_catalog, test_engine, client):
    category_id = B01["categories"]["flour"]["id"]
    anna_password = "Anna-catalog-test-password"
    with Session(test_engine) as session:
        provision(session, anna_password, "Boris-catalog-test-password")

    with TestClient(create_app(engine=test_engine)) as anna:
        headers = _sign_in(anna, "anna", anna_password)

        def add_candidate(key, name, delivery):
            response = anna.post(
                "/api/candidates",
                json={"name": name, "category_id": category_id, "delivery": delivery},
                headers={**headers, "Idempotency-Key": key},
            )
            assert response.status_code == 201
            assert response.json()["selected"] is True
            return response.json()

        no_delivery = add_candidate("no-delivery", "Кандидат без условий", None)
        pickup_only = add_candidate("pickup", "Самовывоз со склада", {
            "pickup_available": True, "pickup_info": "Склад, Екатеринбург",
            "dispatch_location": "Екатеринбург", "tariff_text": "Цена после согласования",
        })
        weight = add_candidate("weight", "Бесплатная доставка от 20 т", {
            "territory_codes": ["ekaterinburg"], "tariff_text": "Уточнить по телефону",
            "free_delivery_from": {"value": 20, "unit": "t"},
        })
        money = add_candidate("money", "Бесплатная доставка от 15 000 ₽", {
            "territory_codes": ["ekaterinburg"],
            "free_delivery_from": {"value": 15000, "unit": "RUB", "qualification": "В пределах ЕКАД"},
        })
        selection = anna.get("/api/me/selection")
        assert selection.status_code == 200
        assert {item["offer"]["id"] for group in selection.json()["groups"] for item in group["items"]} == {
            result["offer"]["id"] for result in (no_delivery, pickup_only, weight, money)
        }

    guest_csrf = client.get("/api/session").json()["csrf_token"]
    weight_id = weight["supplier"]["id"]
    note = client.post(
        f"/api/suppliers/{weight_id}/comments", json={"text": "Уточнить стоимость доставки"},
        headers={"X-CSRF-Token": guest_csrf, "Idempotency-Key": "weight-note"},
    )
    assert note.status_code == 201

    def search(territory, **filters):
        response = client.get("/api/suppliers", params={
            "category_id": category_id, "territory_code": territory, **filters,
        })
        assert response.status_code == 200
        return {row["supplier"]["id"]: row for row in response.json()["items"]}

    pickup_id = pickup_only["supplier"]["id"]
    money_id = money["supplier"]["id"]
    no_delivery_id = no_delivery["supplier"]["id"]
    assert {pickup_id, no_delivery_id} <= search("any").keys()
    local = search("ekaterinburg")
    assert {pickup_id, no_delivery_id}.isdisjoint(local)
    assert local[B01["suppliers"]["b"]["id"]]["assessment"]["delivery"] == "unknown"
    assert local[weight_id]["assessment"]["delivery"] == "manual"
    assert local[weight_id]["offer"]["delivery"]["tariff"]["text"] == "Уточнить по телефону"
    assert local[weight_id]["comment_count"] == 1
    assert weight_id in search("ekaterinburg", has_comments=True)
    assert weight_id not in search("ekaterinburg", confirmed_delivery=True)
    affordable = search("ekaterinburg", max_free_delivery=20000)
    assert weight_id not in affordable
    assert affordable[money_id]["offer"]["delivery"]["free_delivery_from"]["qualification"] == "В пределах ЕКАД"
    assert money_id not in search("ekaterinburg", max_free_delivery=20000, has_comments=True)


def test_order_quantity_and_monetary_minimum_have_distinct_units(b01_catalog, client):
    category_id = B01["categories"]["flour"]["id"]
    search = {"category_id": category_id, "quantity": 500}
    for unit in ("kg", "t", "bag", "piece"):
        assert client.get("/api/suppliers", params={**search, "quantity_unit": unit}).status_code == 200
    response = client.get("/api/suppliers", params={**search, "quantity_unit": "rub"})
    assert response.status_code == 422
    assert response.json()["error"]["fields"][0]["field"] == "quantity_unit"
    response = client.get("/api/suppliers", params={
        "category_id": category_id, "max_minimum": 500, "minimum_unit": "rub",
    })
    assert response.status_code == 200


def test_territory_directory_reads_current_database_and_keeps_parent_codes(b01_catalog, test_engine, client):
    response = client.get("/api/territories")
    assert response.status_code == 200
    assert {item["code"]: item["parent_code"] for item in response.json()["items"]} == {
        "chelyabinsk": None, "ekaterinburg": None,
    }
    with Session(test_engine) as session, session.begin():
        country = db.Territory(code="ru", name="Россия", kind="country")
        region = db.Territory(code="sverdlovsk-oblast", name="Свердловская область", kind="region", parent=country)
        city = session.scalar(select(db.Territory).where(db.Territory.code == "ekaterinburg"))
        city.parent = region

    current = {item["code"]: item for item in client.get("/api/territories").json()["items"]}
    assert current["ru"] == {"code": "ru", "name": "Россия", "kind": "country", "parent_code": None}
    assert current["sverdlovsk-oblast"]["parent_code"] == "ru"
    assert current["ekaterinburg"] == {
        "code": "ekaterinburg", "name": "Екатеринбург", "kind": "city", "parent_code": "sverdlovsk-oblast",
    }
    result = client.get("/api/suppliers", params={
        "category_id": B01["categories"]["flour"]["id"], "territory_code": current["sverdlovsk-oblast"]["code"],
    })
    assert result.status_code == 200
    assert result.json()["items"][0]["assessment"]["delivery"] == "partial"
    assert client.get("/api/categories").json() == CONTRACT["body"]("catalog", "categories")
    openapi = client.get("/api/openapi.json").json()
    assert "get" in openapi["paths"]["/api/territories"]
    assert set(openapi["components"]["schemas"]["TerritoryResponse"]["required"]) == {
        "code", "name", "kind", "parent_code",
    }


def test_category_synonym_resolves_to_existing_id_for_supplier_search(b01_catalog, test_engine, client):
    flour = B01["categories"]["flour"]
    for query in ("МУКА", "  ПШЕНИЧНАЯ   МУКА ", "мука пшеничная"):
        response = client.get("/api/categories", params={"q": query})
        assert response.status_code == 200
        assert response.json() == {"items": [flour]}

    search = client.get("/api/suppliers", params={
        "category_id": flour["id"], "territory_code": "ekaterinburg", "quantity": 500, "quantity_unit": "kg",
    })
    assert search.status_code == 200
    assert search.json()["items"][0]["product"]["category_id"] == flour["id"]
    packaging = client.get("/api/categories", params={"q": "вакуумные пакеты"})
    assert packaging.status_code == 200
    assert packaging.json() == {"items": [B01["categories"]["empty"]]}
    for missing in ("картофель", "нет такой категории"):
        response = client.get("/api/categories", params={"q": missing})
        assert response.status_code == 200
        assert response.json() == {"items": []}
    assert client.get("/api/categories", params={"q": "   "}).status_code == 422

    with Session(test_engine) as session, session.begin():
        category = db.Category(name="Пшеничная мука", normalized_name="пшеничная мука")
        session.add(category)
        session.flush()
        own_id = str(category.id)
    exact = client.get("/api/categories", params={"q": "пшеничная мука"})
    assert exact.json()["items"][0]["id"] == own_id
    original = client.get("/api/categories", params={"q": "мука"})
    assert original.json() == {"items": [flour]}

    operation = client.get("/api/openapi.json").json()["paths"]["/api/categories"]["get"]
    assert any(p["in"] == "query" and p["name"] == "q" and not p["required"] for p in operation["parameters"])
