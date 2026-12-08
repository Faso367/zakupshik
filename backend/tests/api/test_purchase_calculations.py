"""BZ04 via FastAPI and PostgreSQL, including buyer isolation and concurrent edits."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from goulash.api import purchase_calculation
from goulash.api.routers import purchase
from goulash.infrastructure.postgres.catalog_models import Contact, Fact, Offer
from goulash.infrastructure.postgres.purchase_models import PurchaseCalculationRow, PurchaseQuoteRow
from test_purchase_orders import ORDERS, _assert_error, _body, _login, _update, records


@pytest.fixture
def catalog_records(records, test_engine):
    with Session(test_engine) as db:
        offer = db.scalars(select(Offer).where(Offer.supplier_product_id == UUID(records["product"]))).one()
        offer.warehouse = "Восточный"
        db.add_all([
            Contact(company_id=records["supplier"], kind="email", value="sales@example.test"),
            Contact(company_id=records["supplier"], kind="phone", value="+73430000000"),
            Fact(offer=offer, kind="minimum_order", value={"value": "0", "unit": "kg"}),
        ])
        records["offer"] = str(offer.id)
        db.commit()
    return records


def _create(client, headers, records, *, one_item=False):
    payload = _body(records, needed_by=None)
    if one_item:
        payload["items"] = [dict(payload["items"][0], quantity="100")]
    response = client.post(ORDERS, json=payload, headers=headers)
    assert response.status_code == 201, response.text
    order = response.json()
    return f"{ORDERS}/{order['id']}", order


def _calculate(client, path, headers, revision):
    response = client.post(path + "/calculate", headers=headers, json={"revision": revision})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def _put(client, path, headers, calculation, target_id, **terms):
    return client.put(f"{path}/quotes/{target_id}", headers=headers,
                      json={"revision": calculation["revision"], "calculation_id": calculation["id"], **terms})


def _offer_answer(client, path, headers, calculation, **terms):
    item = next(issue for issue in calculation["item_issues"] if issue["reason"] == "sale_unit_unknown")
    return _put(client, path, headers, calculation, item["quote_target_id"], kind="offer", sale_unit="kg", **terms)


def test_saved_empty_estimate_preserves_issues_and_contacts(app, catalog_records, test_engine):
    with TestClient(app) as client:
        headers = _login(client, catalog_records, "anna")
        path, order = _create(client, headers, catalog_records)
        _assert_error(client.get(path + "/calculation"), 404, "not_found")
        _assert_error(client.post(path + "/calculate", json={"revision": 1}), 403, "invalid_csrf")
        estimate = _calculate(client, path, headers, 1)
        assert estimate["variants"] == [] and estimate["best_variant_id"] is None
        issue, missing = estimate["item_issues"]
        assert issue["item_id"] == order["items"][0]["id"]
        assert issue["reason"] == "sale_unit_unknown" and issue["limit"] is None
        assert issue["offer_id"] == catalog_records["offer"] and issue["quote_target_id"] is not None
        assert issue["labels"] == {"supplier_name": "Тестовый поставщик", "product_name": "Мука пшеничная",
                                   "warehouse": "Восточный"}
        assert {(contact["kind"], contact["value"]) for contact in issue["contacts"]} == {
            ("email", "sales@example.test"), ("phone", "+73430000000"),
        }
        assert missing["reason"] == "no_offer" and missing["labels"] is None and missing["contacts"] == []
        with Session(test_engine) as db:
            offer = db.get(Offer, UUID(catalog_records["offer"]))
            offer.warehouse = "Новое имя в источнике"
            db.commit()
        assert client.get(path + "/calculation").json() == estimate
        assert client.get(path).json()["revision"] == 1
        changed = client.put(path, headers=headers, json=_update(order, needed_by="2027-01-19"))
        assert changed.json()["revision"] == 2
        _assert_error(client.get(path + "/calculation"), 409, "calculation_stale")
        _assert_error(client.post(path + "/calculate", headers=headers, json={"revision": 1}),
                      409, "order_revision_conflict")
        updated = _calculate(client, path, headers, 2)
        assert updated["id"] != estimate["id"]
        assert updated["item_issues"][0]["labels"]["warehouse"] == "Новое имя в источнике"


def test_offer_to_item_and_shipment_quotes_then_delete(app, catalog_records, test_engine):
    with TestClient(app) as client:
        headers = _login(client, catalog_records, "anna")
        path, order = _create(client, headers, catalog_records, one_item=True)
        empty = _calculate(client, path, headers, 1)
        response = _offer_answer(client, path, headers, empty, minimum="0", stock="120")
        assert response.status_code == 200, response.text
        assert response.json()["revision"] == 2
        _assert_error(client.get(path + "/calculation"), 409, "calculation_stale")
        estimate = _calculate(client, path, headers, 2)
        assert estimate["unmatched_quote_target_ids"] == []
        (variant,) = estimate["variants"]
        (allocation,) = variant["allocations"]
        (shipment,) = variant["shipments"]
        assert allocation["offer_quote_target_id"] == empty["item_issues"][0]["quote_target_id"]
        assert allocation["quantity"] == "100" and allocation["unit"] == "kg"
        assert allocation["unit_price"]["amount"] is None and allocation["line_total"] is None
        assert allocation["packages"] == []
        assert shipment["tariff"]["amount"] is None and shipment["arrives_by"] is None

        price = {"amount": "64.20", "unit": "kg", "currency": "RUB", "vat": "included"}
        response = _put(client, path, headers, estimate, allocation["id"], kind="item", variant_id=variant["id"],
                        price=price)
        assert response.status_code == 200, response.text
        assert response.json()["revision"] == 3
        estimate = _calculate(client, path, headers, 3)
        (variant,) = estimate["variants"]
        assert variant["allocations"][0]["quote_saved"]
        assert variant["allocations"][0]["line_total"] == {"amount": "6420", "currency": "RUB"}
        assert variant["known_total"] == {"amount": "6420", "currency": "RUB"}
        assert variant["total"] is None and estimate["best_variant_id"] is None

        tariff = {"amount": "0", "unit": "trip", "currency": "RUB", "vat": "unknown"}
        response = _put(client, path, headers, estimate, shipment["id"], kind="shipment", variant_id=variant["id"],
                        tariff=tariff, coverage_confirmed=True, method="external", arrives_by="2027-01-18")
        assert response.status_code == 200, response.text
        assert response.json()["revision"] == 4
        estimate = _calculate(client, path, headers, 4)
        (variant,) = estimate["variants"]
        (quoted_shipment,) = variant["shipments"]
        assert variant["status"] == "complete" and estimate["best_variant_id"] == variant["id"]
        assert variant["total"] == {"amount": "6420", "currency": "RUB"}
        assert quoted_shipment["quote_saved"] and quoted_shipment["method"] == "external"
        assert quoted_shipment["tariff"]["amount"] == "0" and quoted_shipment["cost"]["amount"] == "0"
        assert quoted_shipment["arrives_by"] == "2027-01-18"
        assert quoted_shipment["tariff"]["observed_on"] is None
        with Session(test_engine) as db:
            snapshot = db.get(PurchaseCalculationRow, UUID(order["id"]))
            assert snapshot.revision == 4 and snapshot.format_version == 1
            target = snapshot.payload["variants"][variant["id"]]["shipment"][shipment["id"]]
            assert target["method"] == "supplier"
            assert target["allocations"][0]["destination"] == order["destination"]
            quote = db.get(PurchaseQuoteRow, (UUID(order["id"]), UUID(shipment["id"])))
            assert quote.context == target and quote.terms["tariff"]["amount"] == "0"
            assert quote.answered_on is None and quote.recorded_at.tzinfo is not None

        quote_path = f"{path}/quotes/{shipment['id']}"
        _assert_error(client.delete(quote_path, params={"revision": 4}), 403, "invalid_csrf")
        deleted = client.delete(quote_path, headers=headers, params={"revision": 4})
        assert deleted.status_code == 200 and deleted.json()["revision"] == 5
        _assert_error(client.delete(quote_path, headers=headers, params={"revision": 4}), 409, "order_revision_conflict")
        _assert_error(client.delete(quote_path, headers=headers, params={"revision": 5}), 404, "not_found")
        _assert_error(client.get(path + "/calculation"), 409, "calculation_stale")
        restored = _calculate(client, path, headers, 5)["variants"][0]["shipments"][0]
        assert restored["method"] == "supplier" and restored["cost"]["amount"] is None
        assert "warehouse_unknown" not in restored["reasons"]
        assert restored["arrives_by"] is None and not restored["quote_saved"]


def test_quotes_validate_variant_scope_and_revision(app, catalog_records):
    with TestClient(app) as client:
        headers = _login(client, catalog_records, "anna")
        path, _ = _create(client, headers, catalog_records, one_item=True)
        empty = _calculate(client, path, headers, 1)
        issue = empty["item_issues"][0]
        wrong = _put(client, path, headers, empty, uuid4(), kind="offer", sale_unit="kg")
        _assert_error(wrong, 422, "validation_error")
        same_revision = _calculate(client, path, headers, 1)
        _assert_error(_offer_answer(client, path, headers, empty), 409, "calculation_stale")
        assert _offer_answer(client, path, headers, same_revision).status_code == 200
        estimate = _calculate(client, path, headers, 2)
        (variant,) = estimate["variants"]
        (line,) = variant["allocations"]
        cases = (
            (line["id"], {"kind": "item", "variant_id": str(uuid4()), "availability_confirmed": True},
             "variant_id", "quote_variant_unknown"),
            (line["id"], {"kind": "shipment", "variant_id": variant["id"], "coverage_confirmed": True},
             "target_id", "quote_target_unknown"),
            (line["id"], {"kind": "item", "variant_id": variant["id"],
                           "price": {"amount": "1", "unit": "piece", "currency": "RUB", "vat": "included"}},
             "price.unit", "quote_unit_incompatible"),
            (issue["quote_target_id"], {"kind": "offer", "sale_unit": "bag", "sale_step": "1.5"},
             "sale_step", "quote_whole_quantity_required"),
        )
        for target, terms, field, code in cases:
            response = _put(client, path, headers, estimate, target, **terms)
            _assert_error(response, 422, "validation_error")
            assert {"field": field, "code": code} in response.json()["error"]["fields"]
        assert client.get(path).json()["revision"] == 2
        body = _update(client.get(path).json(), destination={"territory_code": "ekaterinburg", "address": "Другая, 1"})
        assert client.put(path, headers=headers, json=body).status_code == 200
        revised = _calculate(client, path, headers, 3)
        assert revised["variants"] == [] and revised["unmatched_quote_target_ids"] == [issue["quote_target_id"]]
        removed = client.delete(f"{path}/quotes/{issue['quote_target_id']}", headers=headers, params={"revision": 3})
        assert removed.status_code == 200 and removed.json()["revision"] == 4


def test_both_buyers_own_calculations_and_answers(app, catalog_records):
    with TestClient(app) as anna, TestClient(app) as boris, TestClient(app) as guest:
        first = _login(anna, catalog_records, "anna")
        second = _login(boris, catalog_records, "boris")
        for owner, headers, other, other_headers in ((anna, first, boris, second), (boris, second, anna, first)):
            path, _ = _create(owner, headers, catalog_records, one_item=True)
            estimate = _calculate(owner, path, headers, 1)
            quote_target = estimate["item_issues"][0]["quote_target_id"]
            _assert_error(guest.get(path + "/calculation"), 401, "buyer_required")
            _assert_error(guest.post(path + "/calculate", json={"revision": 1}), 401, "buyer_required")
            _assert_error(_offer_answer(owner, path, {}, estimate), 403, "invalid_csrf")
            _assert_error(_offer_answer(other, path, other_headers, estimate), 404, "not_found")
            assert _offer_answer(owner, path, headers, estimate).json()["revision"] == 2
            updated = _calculate(owner, path, headers, 2)
            assert owner.get(path + "/calculation").json() == updated
            _assert_error(other.get(path + "/calculation"), 404, "not_found")
            _assert_error(other.post(path + "/calculate", headers=other_headers, json={"revision": 2}), 404, "not_found")
            _assert_error(other.delete(f"{path}/quotes/{quote_target}", headers=other_headers, params={"revision": 2}),
                          404, "not_found")


def test_quote_cas_allows_only_one_concurrent_write(app, catalog_records, test_engine):
    with TestClient(app) as first, TestClient(app) as second:
        headers = [_login(first, catalog_records, "anna"), _login(second, catalog_records, "anna")]
        path, order = _create(first, headers[0], catalog_records, one_item=True)
        estimate = _calculate(first, path, headers[0], 1)
        start = Barrier(2, timeout=5)

        def write(client, auth, stock):
            start.wait()
            return _offer_answer(client, path, auth, estimate, stock=stock)

        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = [pool.submit(write, client, auth, stock) for client, auth, stock in
                        zip((first, second), headers, ("100", "120"), strict=True)]
            responses = [attempt.result(timeout=15) for attempt in attempts]
        success, rejected = sorted(responses, key=lambda response: response.status_code)
        assert success.status_code == 200 and success.json()["revision"] == 2
        _assert_error(rejected, 409, "order_revision_conflict")
        winning_stock = "100" if responses[0].status_code == 200 else "120"
        with Session(test_engine) as db:
            quote = db.scalars(select(PurchaseQuoteRow).where(PurchaseQuoteRow.order_id == UUID(order["id"]))).one()
            assert quote.terms["stock"] == winning_stock


def test_calculation_does_not_hold_write_lock_and_cannot_save_after_an_edit(app, catalog_records, monkeypatch):
    entered, finish = Event(), Event()
    calculate = purchase_calculation.calculate

    def blocked(*args, **kwargs):
        entered.set()
        assert finish.wait(timeout=10)
        return calculate(*args, **kwargs)

    monkeypatch.setattr(purchase_calculation, "calculate", blocked)
    with TestClient(app) as first, TestClient(app) as second, ThreadPoolExecutor(max_workers=1) as pool:
        first_headers = _login(first, catalog_records, "anna")
        second_headers = _login(second, catalog_records, "anna")
        path, order = _create(first, first_headers, catalog_records)
        pending = pool.submit(first.post, path + "/calculate", headers=first_headers, json={"revision": 1})
        try:
            assert entered.wait(timeout=5)
            response = second.put(path, headers=second_headers, json=_update(order, needed_by="2027-01-19"))
            assert response.status_code == 200 and response.json()["revision"] == 2
        finally:
            finish.set()
        _assert_error(pending.result(timeout=5), 409, "order_revision_conflict")
        _assert_error(first.get(path + "/calculation"), 404, "not_found")


def test_catalog_warehouse_allows_full_estimate_with_confirmed_pack_rate(app, catalog_records, test_engine):
    with TestClient(app) as client:
        headers = _login(client, catalog_records, "anna")
        path, _ = _create(client, headers, catalog_records, one_item=True)
        empty = _calculate(client, path, headers, 1)
        target = empty["item_issues"][0]["quote_target_id"]
        response = _put(
            client, path, headers, empty, target, kind="offer", sale_unit="bag", stock="4",
            packages=[{"unit": "bag", "content": {"value": "25", "unit": "kg"}}],
        )
        assert response.status_code == 200, response.text
        estimate = _calculate(client, path, headers, 2)
        (variant,) = estimate["variants"]
        (line,) = variant["allocations"]
        assert line["sales_quantity"] == {"value": "4", "unit": "bag"}
        assert line["packages"] == [{"unit": "bag", "content": {"value": "25", "unit": "kg"}}]
        response = _put(
            client, path, headers, estimate, line["id"], kind="item", variant_id=variant["id"],
            price={"amount": "1605", "unit": "bag", "currency": "RUB", "vat": "included"},
        )
        assert response.status_code == 200, response.text
        estimate = _calculate(client, path, headers, 3)
        (variant,) = estimate["variants"]
        assert variant["known_total"]["amount"] == "6420" and variant["total"] is None
        response = _put(
            client, path, headers, estimate, variant["shipments"][0]["id"], kind="shipment", variant_id=variant["id"],
            tariff={"amount": "250", "unit": "trip", "currency": "RUB", "vat": "included"}, coverage_confirmed=True,
        )
        assert response.status_code == 200, response.text
        estimate = _calculate(client, path, headers, 4)
        (finished,) = estimate["variants"]
        assert finished["status"] == "complete" and estimate["best_variant_id"] == finished["id"]
        assert finished["total"] == {"amount": "6670", "currency": "RUB"}
        with Session(test_engine) as db:
            db.get(Offer, UUID(catalog_records["offer"])).warehouse = "Западный"
            db.commit()
        moved = _calculate(client, path, headers, 4)
        assert not moved["variants"]
        assert {line["id"], variant["shipments"][0]["id"], target} == set(moved["unmatched_quote_target_ids"])
        response = _put(
            client, path, headers, moved, moved["item_issues"][0]["quote_target_id"],
            kind="offer", sale_unit="bag", stock="4",
            packages=[{"unit": "bag", "content": {"value": "25", "unit": "kg"}}],
        )
        assert response.status_code == 200
        fresh = _calculate(client, path, headers, 5)
        (new_variant,) = fresh["variants"]
        assert not new_variant["allocations"][0]["quote_saved"]
        assert not new_variant["shipments"][0]["quote_saved"]
        assert new_variant["total"] is None and fresh["best_variant_id"] is None
