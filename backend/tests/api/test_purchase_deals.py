"""BZ05 through FastAPI and PostgreSQL using both buyer accounts."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from goulash.api.purchase_calculation import PURCHASE_ZONE
from goulash.infrastructure.postgres.catalog_models import Company, DeliveryRule, Fact, Offer
from goulash.infrastructure.postgres.purchase_models import PurchaseConfirmationRow, PurchaseDealRow
from test_purchase_calculations import _calculate, _put, catalog_records
from test_purchase_orders import ORDERS, _assert_error, _body, _login, _update, records

DEALS = "/api/me/purchase-deals"
NET = "1234.123456"
VAT = "20.123456"
GROSS = format(Decimal(NET) * (1 + Decimal(VAT) / 100), "f")


def _today():
    return datetime.now(PURCHASE_ZONE).date()


def _save(response, status=200):
    assert response.status_code == status, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def _estimate(client, headers, records, *, quantity="100", needed_by=None, arrives_on=None, key="order", method="external", tariff="31.25"):
    order = _save(client.post(ORDERS, headers=headers, json=_body(
        records, request_key=key, needed_by=needed_by,
        items=[{"category_id": records["flour"], "product_id": records["product"], "quantity": quantity, "unit": "kg"}],
    )), 201)
    path = f"{ORDERS}/{order['id']}"
    empty = _calculate(client, path, headers, 1)
    target_id = empty["item_issues"][0]["quote_target_id"]
    _save(_put(
        client, path, headers, empty, target_id, kind="offer", sale_unit="bag", stock="12",
        packages=[{"unit": "bag", "content": {"value": "25", "unit": "kg"}}],
    ))
    estimate = _calculate(client, path, headers, 2)
    variant = estimate["variants"][0]
    allocation = variant["allocations"][0]
    _save(_put(
        client, path, headers, estimate, allocation["id"], kind="item", variant_id=variant["id"],
        price={"amount": NET, "unit": "bag", "currency": "RUB", "vat": "excluded", "vat_rate": VAT},
    ))
    partial = _calculate(client, path, headers, 3)
    variant = partial["variants"][0]
    _save(_put(
        client, path, headers, partial, variant["shipments"][0]["id"], kind="shipment", variant_id=variant["id"],
        tariff={"amount": tariff, "unit": "trip", "currency": "RUB", "vat": "included"},
        coverage_confirmed=True, method=method, arrives_by=arrives_on,
    ))
    estimate = _calculate(client, path, headers, 4)
    variant = next(variant for variant in estimate["variants"] if variant["status"] == "complete")
    return path, order, partial, estimate, variant


def _confirm_body(estimate, variant, **changes):
    return {"revision": estimate["revision"], "request_key": "confirm", "calculation_id": estimate["id"],
            "variant_id": variant["id"], "accept_surplus": False, **changes}


def _receipt_body(confirmed, variant, **changes):
    return {
        "revision": confirmed["revision"], "request_key": "receive", "received_on": _today().isoformat(),
        "allocations": [{"allocation_id": line["id"], "quantity": "98", "unit_price": GROSS}
                        for line in variant["allocations"]],
        "shipments": [{"shipment_id": shipment["id"], "cost": "35.25"} for shipment in variant["shipments"]],
        **changes,
    }


def test_buyer_can_confirm_pickup_from_named_warehouse(app, catalog_records, test_engine):
    with Session(test_engine) as db, db.begin():
        rule = DeliveryRule(offer_id=UUID(catalog_records["offer"]), method="pickup")
        db.add(rule)
        db.flush()
        db.add(Fact(offer_id=rule.offer_id, delivery_rule_id=rule.id, kind="pickup_address", value="Восточный"))
    with TestClient(app) as client:
        headers = _login(client, catalog_records, "anna")
        day = _today().isoformat()
        path, _, _, estimate, variant = _estimate(client, headers, catalog_records, method=None, tariff="0",
                                                  needed_by=day, arrives_on=day)
        shipment = variant["shipments"][0]
        assert shipment["method"] == "pickup" and shipment["cost"]["amount"] == "0"
        confirmed = _save(client.post(path + "/confirm", headers=headers, json=_confirm_body(estimate, variant)))
        assert confirmed["status"] == "awaiting_delivery"


def test_buyers_confirm_receive_view_and_repeat_their_own_deals(app, catalog_records, test_engine):
    with TestClient(app) as anna, TestClient(app) as boris, TestClient(app) as guest:
        profiles = [
            (client, _login(client, catalog_records, name)) for client, name in ((anna, "anna"), (boris, "boris"))
        ]
        completed = []
        deadline = (_today() + timedelta(days=2)).isoformat()
        for client, headers in profiles:
            path, order, _, estimate, variant = _estimate(
                client, headers, catalog_records, needed_by=deadline, arrives_on=deadline,
            )
            _assert_error(client.get(path + "/confirmation"), 404, "not_found")
            confirm = _confirm_body(estimate, variant)
            _assert_error(client.post(path + "/confirm", json=confirm), 403, "invalid_csrf")
            confirmed = _save(client.post(path + "/confirm", headers=headers, json=confirm))
            assert (confirmed["status"], confirmed["revision"]) == ("awaiting_delivery", 5)
            assert _save(client.get(ORDERS, params={"status": "awaiting_delivery"}))["items"][0]["id"] == order["id"]
            frozen = _save(client.get(path + "/confirmation"))
            assert frozen["calculation_id"] == estimate["id"] and frozen["variant"] == variant
            assert frozen["deal_id"] is None
            _assert_error(client.put(path, headers=headers, json=_update(confirmed)), 409, "order_status_conflict")
            _assert_error(
                client.post(path + "/confirm", headers=headers, json={**confirm, "accept_surplus": True}),
                409, "idempotency_key_conflict",
            )

            receipt = _receipt_body(confirmed, variant)
            _assert_error(client.post(path + "/receive", json=receipt), 403, "invalid_csrf")
            deal = _save(client.post(path + "/receive", headers=headers, json=receipt))
            assert deal["order_id"] == order["id"]
            assert deal["received_on"] == receipt["received_on"] and deal["confirmed_at"] == frozen["confirmed_at"]
            assert deal["destination"] == order["destination"]
            assert _save(client.get(path + "/confirmation")) == {**frozen, "deal_id": deal["id"]}
            assert _save(client.post(path + "/confirm", headers=headers, json=confirm)) == confirmed
            assert _save(client.post(path + "/receive", headers=headers, json=receipt)) == deal
            assert (_save(client.get(path))["status"], _save(client.get(path))["revision"]) == ("received", 6)
            (line,) = deal["allocations"]
            (shipment,) = deal["shipments"]
            expected = (Decimal(GROSS) * Decimal(98) / 25).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            assert len(GROSS.split(".")[1]) == 14
            assert Decimal(line["unit_price"]) == Decimal(GROSS)
            assert (line["quantity"], line["unit"], line["price_unit"]) == ("98", "kg", "bag")
            assert Decimal(line["line_total"]["amount"]) == expected
            assert shipment["cost"] == {"amount": "35.25", "currency": "RUB"}
            assert Decimal(deal["total"]["amount"]) == expected + Decimal("35.25")
            completed.append((path, order, confirm, receipt, deal))

        with Session(test_engine) as db:
            db.get(Company, catalog_records["supplier"]).name = "Новое имя поставщика"
            offer = db.get(Offer, UUID(catalog_records["offer"]))
            db.add(Fact(offer=offer, kind="price", value={
                "kind": "fixed", "amount": "2000", "currency": "RUB", "unit": "bag",
            }))
            db.commit()

        for index, (client, headers) in enumerate(profiles):
            path, order, _, _, deal = completed[index]
            other, _, foreign_confirm, foreign_receipt, other_deal = completed[1 - index]
            deal_path = f"{DEALS}/{deal['id']}"
            other_deal_path = f"{DEALS}/{other_deal['id']}"
            unknown_deal = f"{DEALS}/{uuid4()}"
            assert _save(client.get(DEALS, params={"limit": 1})) == {
                "items": [deal], "limit": 1, "offset": 0, "has_more": False,
            }
            assert _save(client.get(DEALS, params={"offset": 1}))["items"] == []
            assert _save(client.get(deal_path)) == deal
            assert deal["allocations"][0]["labels"]["supplier_name"] == "Тестовый поставщик"
            _assert_error(client.post(deal_path + "/repeat", json={"request_key": "repeat"}), 403, "invalid_csrf")
            for fn, actual_path, missing_path, kwargs in (
                (client.get, other_deal_path, unknown_deal, {}),
                (client.get, other + "/confirmation", f"{ORDERS}/{uuid4()}/confirmation", {}),
                (client.post, other + "/confirm", f"{ORDERS}/{uuid4()}/confirm", {"json": foreign_confirm}),
                (client.post, other + "/receive", f"{ORDERS}/{uuid4()}/receive", {"json": foreign_receipt}),
                (client.post, other_deal_path + "/repeat", unknown_deal + "/repeat", {"json": {"request_key": "repeat"}}),
            ):
                denied = fn(actual_path, headers=headers, **kwargs)
                _assert_error(denied, 404, "not_found")
                assert denied.json() == fn(missing_path, headers=headers, **kwargs).json()
            repeat = _save(client.post(deal_path + "/repeat", headers=headers, json={"request_key": "repeat"}), 201)
            assert repeat["status"] == "draft" and repeat["revision"] == 1
            assert repeat["needed_by"] is None and repeat["destination"] == order["destination"]
            assert repeat["items"][0]["quantity"] == "100"
            assert repeat["items"][0]["id"] != order["items"][0]["id"]
            assert repeat["items"][0]["product_id"] == order["items"][0]["product_id"]
            repeat_path = f"{ORDERS}/{repeat['id']}"
            _assert_error(client.get(repeat_path + "/calculation"), 404, "not_found")
            empty = _calculate(client, repeat_path, headers, 1)
            target_id = empty["item_issues"][0]["quote_target_id"]
            _save(_put(
                client, repeat_path, headers, empty, target_id, kind="offer", sale_unit="bag", stock="12",
                packages=[{"unit": "bag", "content": {"value": "25", "unit": "kg"}}],
            ))
            recalculated = _calculate(client, repeat_path, headers, 2)
            product = recalculated["variants"][0]["allocations"][0]
            assert product["unit_price"]["amount"] == "2000" and not product["quote_saved"]
            assert product["labels"]["supplier_name"] == "Новое имя поставщика"
            assert _save(client.post(deal_path + "/repeat", headers=headers, json={"request_key": "repeat"}), 201) == repeat
            _assert_error(guest.get(path + "/confirmation"), 401, "buyer_required")
        _assert_error(guest.get(DEALS), 401, "buyer_required")


def test_confirm_rejects_previous_estimate_partial_variant_surplus_and_catalog_changes(app, catalog_records, test_engine):
    with TestClient(app) as client:
        headers = _login(client, catalog_records, "anna")
        path, _, partial, estimate, variant = _estimate(client, headers, catalog_records, quantity="101")
        previous = _confirm_body(partial, partial["variants"][0])
        _assert_error(client.post(path + "/confirm", json=previous, headers=headers), 409, "order_revision_conflict")
        stale = _confirm_body(partial, partial["variants"][0], revision=estimate["revision"])
        _assert_error(client.post(path + "/confirm", json=stale, headers=headers), 409, "calculation_stale")
        assert variant["surplus"][0]["surplus"] == {"value": "24", "unit": "kg"}
        body = _confirm_body(estimate, variant)
        _assert_error(client.post(path + "/confirm", json=body, headers=headers), 409, "purchase_surplus_confirmation_required")
        body["accept_surplus"] = True
        with Session(test_engine) as db:
            company = db.get(Company, catalog_records["supplier"])
            company.publication_status = "draft"
            db.commit()
        _assert_error(client.post(path + "/confirm", json=body, headers=headers), 409, "calculation_stale")
        with Session(test_engine) as db:
            db.get(Company, catalog_records["supplier"]).publication_status = "published"
            offer = db.get(Offer, UUID(catalog_records["offer"]))
            db.add(Fact(offer=offer, kind="price", value={"kind": "fixed", "amount": "17", "currency": "RUB", "unit": "kg"}))
            db.commit()
        _assert_error(client.post(path + "/confirm", json=body, headers=headers), 409, "calculation_stale")
        assert _save(client.get(path))["revision"] == 4
        refreshed = _calculate(client, path, headers, 4)
        selected = next(variant for variant in refreshed["variants"] if variant["status"] == "complete")
        assert selected["allocations"][0]["quantity"] == "125"
        _save(client.post(path + "/confirm", json=_confirm_body(refreshed, selected, accept_surplus=True), headers=headers))

        empty_path, _, history_partial, _, _ = _estimate(client, headers, catalog_records, key="partial")
        # Restore the pre-answer conditions by removing the shipment quote, then calculate at the new revision.
        old_shipment = history_partial["variants"][0]["shipments"][0]["id"]
        _save(client.delete(f"{empty_path}/quotes/{old_shipment}", params={"revision": 4}, headers=headers))
        current_partial = _calculate(client, empty_path, headers, 5)
        response = client.post(empty_path + "/confirm", headers=headers,
                               json=_confirm_body(current_partial, current_partial["variants"][0], request_key="partial"))
        _assert_error(response, 409, "purchase_variant_incomplete")


@pytest.mark.parametrize("with_deadline,error", [
    (True, "purchase_deadline_expired"),
    (False, "purchase_shipment_date_expired"),
])
def test_confirm_checks_deadline_and_promised_arrival_dates(app, catalog_records, with_deadline, error):
    with TestClient(app) as client:
        headers = _login(client, catalog_records, "anna")
        yesterday = (_today() - timedelta(days=1)).isoformat()
        path, _, _, estimate, variant = _estimate(
            client, headers, catalog_records, needed_by=yesterday if with_deadline else None, arrives_on=yesterday,
        )
        _assert_error(client.post(path + "/confirm", json=_confirm_body(estimate, variant), headers=headers), 409, error)


def test_receipt_requires_all_and_only_planned_entries_and_valid_amounts(app, catalog_records):
    with TestClient(app) as client:
        headers = _login(client, catalog_records, "anna")
        path, _, _, estimate, variant = _estimate(client, headers, catalog_records)
        skipped = _receipt_body(estimate, variant)
        _assert_error(client.post(path + "/receive", json=skipped, headers=headers), 409, "order_status_conflict")
        confirmed = _save(client.post(path + "/confirm", json=_confirm_body(estimate, variant), headers=headers))
        body = _receipt_body(confirmed, variant)
        (line,) = body["allocations"]
        (shipment,) = body["shipments"]
        cases = [
            ({"allocations": []}, "allocations", "missing_receipt_entries"),
            ({"allocations": [line, line]}, "allocations.1.allocation_id", "duplicate_receipt_entry"),
            ({"shipments": [{**shipment, "shipment_id": str(uuid4())}]}, "shipments.0.shipment_id", "unknown_receipt_entry"),
            ({"shipments": [dict(shipment, cost="1.001")]}, "shipments.0.cost", "string_pattern_mismatch"),
            ({"allocations": [dict(line, unit_price="1.123456789012345")]}, "allocations.0.unit_price", "string_pattern_mismatch"),
            ({"received_on": (_today() + timedelta(days=1)).isoformat()}, "received_on", "receipt_date_in_future"),
        ]
        for changes, field, code in cases:
            response = client.post(path + "/receive", headers=headers, json={**body, **changes})
            _assert_error(response, 422, "validation_error")
            assert {"field": field, "code": code} in response.json()["error"]["fields"]
        assert _save(client.get(path))["revision"] == 5
        assert _save(client.get(DEALS))["items"] == []
        body["allocations"] = [dict(line, quantity="0", unit_price="1999999999999.12345678901234")]
        deal = _save(client.post(path + "/receive", headers=headers, json=body))
        assert deal["allocations"][0]["line_total"] == {"amount": "0", "currency": "RUB"}


def test_concurrent_replays_of_each_transition_apply_once(app, catalog_records, test_engine):
    with TestClient(app) as client:
        headers = _login(client, catalog_records, "anna")
        path, order, _, estimate, variant = _estimate(client, headers, catalog_records)
        cookies = dict(client.cookies)

        def race(url, *bodies):
            start = Barrier(len(bodies))

            def post(payload):
                with TestClient(app, cookies=cookies) as concurrent:
                    start.wait(timeout=10)
                    return concurrent.post(url, json=payload, headers=headers)

            with ThreadPoolExecutor(max_workers=len(bodies)) as executor:
                return list(executor.map(post, bodies))

        confirm = _confirm_body(estimate, variant)
        confirmed, confirmation_replay = map(_save, race(path + "/confirm", confirm, confirm))
        assert confirmed == confirmation_replay
        receipt = _receipt_body(confirmed, variant)
        deal, receipt_replay = map(_save, race(path + "/receive", receipt, receipt))
        assert deal == receipt_replay
        for endpoint, body in (("confirm", confirm), ("receive", receipt)):
            response = client.post(path + "/" + endpoint, headers=headers, json={**body, "request_key": "another"})
            _assert_error(response, 409, "order_revision_conflict")
        assert _save(client.get(path))["revision"] == 6
        repeated = race(f"{DEALS}/{deal['id']}/repeat",
                        {"request_key": "repeat"}, {"request_key": "repeat"}, {"request_key": "another"})
        first, replay, independent = (_save(response, 201) for response in repeated)
        assert first == replay and first["id"] != independent["id"]
        assert {item["id"] for item in _save(client.get(ORDERS))["items"]} == {order["id"], first["id"], independent["id"]}
        with Session(test_engine) as db:
            assert db.scalar(select(func.count()).select_from(PurchaseConfirmationRow)) == 1
            assert db.scalar(select(func.count()).select_from(PurchaseDealRow)) == 1
