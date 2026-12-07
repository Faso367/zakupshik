"""BZ02 through the HTTP app, with two real buyer sessions and isolated PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from goulash.application.merge import merge_companies
from goulash.infrastructure.postgres.catalog_models import Category, Company, Offer, SupplierProduct, Territory
from goulash.infrastructure.postgres.merge import PostgresCompanyMerge
from goulash.infrastructure.postgres.purchase_models import PurchaseOrderRow, PurchaseRequestRow
from goulash.management.demo_buyers import provision

ORDERS = "/api/me/purchase-orders"
UNITS = "/api/purchase-units"
SESSION = "/api/session"
CSRF = "X-CSRF-Token"


@pytest.fixture
def records(test_engine):
    passwords = {name: uuid4().hex for name in ("anna", "boris")}
    with Session(test_engine) as db:
        provision(db, passwords["anna"], passwords["boris"])
        flour = Category(name="Мука", normalized_name="мука")
        sugar = Category(name="Сахар", normalized_name="сахар")
        product = SupplierProduct(name="Мука пшеничная", offers=[Offer(category=flour)])
        supplier = Company(name="Тестовый поставщик", publication_status="published", products=[product])
        db.add_all([supplier, sugar, Territory(code="ekaterinburg", name="Екатеринбург", kind="city")])
        db.flush()
        records = {"flour": str(flour.id), "sugar": str(sugar.id), "product": str(product.id),
                   "supplier": supplier.id, "passwords": passwords}
        db.commit()
        return records


def _login(client, records, name):
    guest = client.get(SESSION).json()
    response = client.post(SESSION, json={"username": name, "password": records["passwords"][name]},
                           headers={CSRF: guest["csrf_token"]})
    assert response.status_code == 200
    return {CSRF: response.json()["csrf_token"]}


def _body(records, **changes):
    return {
        "request_key": "draft-test", "destination": {"territory_code": "ekaterinburg", "address": "Тестовая, 7"},
        "needed_by": "2026-12-15", "items": [
            {"category_id": records["flour"], "product_id": records["product"], "quantity": "100.125", "unit": "kg"},
            {"category_id": records["sugar"], "description": "Белый сахар", "quantity": "50", "unit": "kg"},
        ], **changes,
    }


def _update(order, *, items=None, **changes):
    return {
        "revision": order["revision"], "destination": order["destination"], "needed_by": order["needed_by"],
        "items": [{key: value for key, value in item.items() if key != "needs_reselection"}
                  for item in (order["items"] if items is None else items)], **changes,
    }


def _assert_error(response, status, code):
    assert response.status_code == status, response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["error"]["code"] == code


def test_two_buyers_can_create_read_and_edit_only_their_own_orders(app, records):
    with TestClient(app) as anna, TestClient(app) as boris:
        headers = [_login(anna, records, "anna"), _login(boris, records, "boris")]
        orders = []
        for client, own_headers in zip((anna, boris), headers, strict=True):
            response = client.post(ORDERS, json=_body(records), headers=own_headers)
            assert response.status_code == 201, response.text
            assert response.headers["cache-control"] == "no-store"
            order = response.json()
            assert order["revision"] == 1 and order["status"] == "draft"
            assert order["items"][0]["quantity"] == "100.125"
            assert "buyer_id" not in order
            orders.append(order)
        assert orders[0]["id"] != orders[1]["id"]

        for client, own_headers, own, other in (
            (anna, headers[0], orders[0], orders[1]), (boris, headers[1], orders[1], orders[0]),
        ):
            inventory = client.get(ORDERS)
            assert inventory.status_code == 200 and inventory.headers["cache-control"] == "no-store"
            assert [(item["id"], item["item_count"]) for item in inventory.json()["items"]] == [(own["id"], 2)]
            path = f"{ORDERS}/{own['id']}"
            assert client.get(path).json() == own
            other_path = f"{ORDERS}/{other['id']}"
            unknown_path = f"{ORDERS}/{uuid4()}"
            for method, kwargs in ((client.get, {}), (client.put, {"headers": own_headers, "json": _update(other)})):
                denied = method(other_path, **kwargs)
                _assert_error(denied, 404, "not_found")
                assert denied.json() == method(unknown_path, **kwargs).json()

            replaced = _update(own, items=[own["items"][1], own["items"][0], {
                "category_id": records["flour"], "quantity": "1", "unit": "pallet",
            }])
            edited = client.put(path, json=replaced, headers=own_headers)
            assert edited.status_code == 200, edited.text
            result = edited.json()
            assert result["revision"] == 2
            assert [item["id"] for item in result["items"][:2]] == [item["id"] for item in own["items"][::-1]]
            assert result == client.get(path).json()
            _assert_error(client.put(path, json=replaced, headers=own_headers), 409, "order_revision_conflict")

        anna_path = f"{ORDERS}/{orders[0]['id']}"
        stored = anna.get(anna_path).json()
        assert anna.delete(SESSION, headers=headers[0]).status_code == 200
        _assert_error(anna.get(anna_path), 401, "buyer_required")
        _login(anna, records, "boris")
        _assert_error(anna.get(anna_path), 404, "not_found")
        with TestClient(app) as new_session:
            _login(new_session, records, "anna")
            assert new_session.get(anna_path).json() == stored


def test_guest_and_stale_csrf_are_rejected(app, records):
    with TestClient(app) as client:
        body = _body(records)
        _assert_error(client.get(ORDERS), 401, "buyer_required")
        _assert_error(client.post(ORDERS, json=body), 401, "buyer_required")
        stale = {CSRF: client.get(SESSION).json()["csrf_token"]}
        headers = _login(client, records, "anna")
        _assert_error(client.post(ORDERS, json=body, headers=stale), 403, "invalid_csrf")
        blank = {"request_key": "empty-order", "destination": {}, "items": []}
        response = client.post(ORDERS, json=blank, headers=headers)
        assert response.status_code == 201
        order = response.json()
        assert order["destination"] == {"territory_code": None, "address": None} and not order["items"]
        path = f"{ORDERS}/{order['id']}"
        _assert_error(client.put(path, json=_update(order)), 403, "invalid_csrf")
        assert client.get(path).json() == order


def test_concurrent_replays_create_one_order_and_detect_changed_body(app, records, test_engine):
    with TestClient(app) as first, TestClient(app) as second:
        headers = [_login(first, records, "anna"), _login(second, records, "anna")]
        clients = (first, second)
        start = Barrier(2, timeout=5)

        def create(index):
            start.wait()
            return clients[index].post(ORDERS, json=_body(records), headers=headers[index])

        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(create, (0, 1)))
        assert [response.status_code for response in responses] == [201, 201]
        order = responses[0].json()
        assert responses[1].json() == order

        body = _body(records)
        body["items"][0]["quantity"] = "100.1250"
        assert first.post(ORDERS, json=body, headers=headers[0]).json() == order
        body["items"][0]["quantity"] = "200"
        _assert_error(first.post(ORDERS, json=body, headers=headers[0]), 409, "idempotency_key_conflict")
        with test_engine.connect() as db:
            assert db.scalar(sa.select(sa.func.count()).select_from(PurchaseOrderRow)) == 1
            assert db.scalar(sa.select(sa.func.count()).select_from(PurchaseRequestRow)) == 1


def test_concurrent_updates_keep_the_winning_revision(app, records):
    with TestClient(app) as first, TestClient(app) as second:
        headers = [_login(first, records, "anna"), _login(second, records, "anna")]
        clients = (first, second)
        order = first.post(ORDERS, json=_body(records), headers=headers[0]).json()
        path = f"{ORDERS}/{order['id']}"
        start = Barrier(2, timeout=5)

        def edit(index):
            body = _update(order)
            body["items"][0]["quantity"] = str(200 + index)
            start.wait()
            return clients[index].put(path, json=body, headers=headers[index])

        with ThreadPoolExecutor(2) as pool:
            responses = sorted(pool.map(edit, (0, 1)), key=lambda response: response.status_code)
        assert responses[0].status_code == 200
        _assert_error(responses[1], 409, "order_revision_conflict")
        assert first.get(path).json() == responses[0].json()
        assert responses[0].json()["revision"] == 2
        assert first.post(ORDERS, json=_body(records), headers=headers[0]).json() == responses[0].json()


def test_validation_rolls_back_key_and_replacement(app, records):
    with TestClient(app) as client:
        headers = _login(client, records, "anna")
        body = _body(records)
        body["items"][0].update(category_id=records["sugar"], unit="bag", quantity="1.25")
        invalid = client.post(ORDERS, json=body, headers=headers)
        _assert_error(invalid, 422, "validation_error")
        assert invalid.json()["error"]["fields"] == [
            {"field": "items.0.product_id", "code": "product_not_in_category"},
            {"field": "items.0.quantity", "code": "whole_quantity_required"},
        ]
        order_response = client.post(ORDERS, json=_body(records), headers=headers)
        assert order_response.status_code == 201
        order = order_response.json()
        path = f"{ORDERS}/{order['id']}"
        other = client.post(ORDERS, json=_body(records, request_key="other"), headers=headers).json()
        item = order["items"][0]
        for item_id, expected_code in ((item["id"], "duplicate_item_id"), (other["items"][0]["id"], "unknown_item_id")):
            invalid = client.put(path, json=_update(order, items=[item, {**item, "id": item_id}]), headers=headers)
            _assert_error(invalid, 422, "validation_error")
            assert invalid.json()["error"]["fields"] == [{"field": "items.1.id", "code": expected_code}]
        for quantity in (1, "0", "NaN", "1e3", "1.0000001"):
            invalid = client.put(path, json=_update(order, items=[{**item, "quantity": quantity}]), headers=headers)
            _assert_error(invalid, 422, "validation_error")
            assert invalid.json()["error"]["fields"][0]["field"] == "items.0.quantity"
        for invalid_date in ("2026-02-31", "2026-12-15T00:00:00", 1_798_172_800):
            invalid = client.put(path, json=_update(order, needed_by=invalid_date), headers=headers)
            _assert_error(invalid, 422, "validation_error")
            assert invalid.json()["error"]["fields"][0]["field"] == "needed_by"
        assert client.get(path).json() == order
        edited = client.put(path, json=_update(order, items=[item]), headers=headers)
        assert edited.status_code == 200 and len(edited.json()["items"]) == 1
        assert client.get(path).json() == edited.json()


def test_missing_catalog_selection_is_visible_and_can_be_reselected(app, records, test_engine):
    with TestClient(app) as client:
        headers = _login(client, records, "anna")
        order = client.post(ORDERS, json=_body(records), headers=headers).json()
        path = f"{ORDERS}/{order['id']}"
        with Session(test_engine) as db, db.begin():
            survivor = Company(name="Объединённый поставщик", publication_status="published")
            db.add(survivor)
            db.flush()
            merge_companies(PostgresCompanyMerge(db), survivor.id, records["supplier"])
            survivor_id = survivor.id
        assert client.get(path).json() == order
        with test_engine.begin() as db:
            db.execute(sa.update(Company).where(Company.id == survivor_id).values(publication_status="draft"))
        stale = client.get(path).json()
        assert [item["needs_reselection"] for item in stale["items"]] == [True, False]
        assert stale["items"][0]["product_id"] == records["product"]
        updated = client.put(path, json=_update(stale, needed_by=None), headers=headers).json()
        assert updated["items"][0]["needs_reselection"]
        body = _update(updated)
        body["items"][0]["product_id"] = None
        saved = client.put(path, json=body, headers=headers).json()
        assert saved["items"][0]["id"] == order["items"][0]["id"]
        assert saved["items"][0]["needs_reselection"] is False


def test_list_pagination_status_and_read_only_after_confirm(app, records, test_engine):
    with TestClient(app) as client:
        headers = _login(client, records, "anna")
        orders = [client.post(ORDERS, json=_body(records, request_key=f"draft-{i}"), headers=headers).json()
                  for i in range(3)]
        middle = orders[1]
        with test_engine.begin() as db:
            db.execute(sa.update(PurchaseOrderRow).where(PurchaseOrderRow.id == UUID(middle["id"]))
                       .values(status="awaiting_delivery", updated_at=sa.func.clock_timestamp()))
        page = client.get(ORDERS, params={"status": "draft", "limit": 1}).json()
        assert [item["id"] for item in page["items"]] == [orders[2]["id"]]
        assert (page["offset"], page["limit"], page["has_more"]) == (0, 1, True)
        page = client.get(ORDERS, params={"status": "draft", "limit": 1, "offset": 1}).json()
        assert [item["id"] for item in page["items"]] == [orders[0]["id"]]
        assert page["has_more"] is False
        assert [item["id"] for item in client.get(ORDERS, params={"status": "awaiting_delivery"}).json()["items"]] == [middle["id"]]
        path = f"{ORDERS}/{middle['id']}"
        _assert_error(client.put(path, json=_update(middle), headers=headers), 409, "order_status_conflict")


def test_public_units_support_synonyms_exact_scales_and_unscaled_packages(client):
    response = client.get(UNITS)
    assert response.status_code == 200
    units = {unit["code"]: unit for unit in response.json()["items"]}
    assert set(units) == {"kg", "t", "bag", "piece", "g", "l", "ml", "pack", "box", "pallet"}
    assert [(units[code]["base_unit"], units[code]["scale_to_base"]) for code in ("t", "g", "ml")] == [
        ("kg", "1000"), ("kg", "0.001"), ("l", "0.001"),
    ]
    for code in ("bag", "pack", "box", "pallet"):
        assert units[code]["dimension"] == "package"
        assert units[code]["scale_to_base"] is None and units[code]["decimal_places"] == 0
    assert client.get(UNITS, params={"q": "  ПОДДОН  ", "limit": 1}).json()["items"] == [units["pallet"]]
    assert client.get(UNITS, params={"q": "несуществующая единица"}).json() == {"items": []}
