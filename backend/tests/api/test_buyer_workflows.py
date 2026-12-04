"""Buyer workflows against the real HTTP app and a private PostgreSQL schema."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
from threading import Barrier
from uuid import uuid4

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from goulash.application.comments import COMMENT_RATE_LIMIT
from goulash.infrastructure.postgres import catalog_models as catalog_db
from goulash.infrastructure.postgres import community as community_db
from goulash.infrastructure.postgres.comments import public_comments
from goulash.infrastructure.postgres.negotiations import contact_status_rows
from goulash.infrastructure.postgres.selection import selection_items
from goulash.infrastructure.postgres.session import buyer_sessions, buyers
from goulash.main import create_app
from goulash.management.demo_buyers import provision

ANNA_PASSWORD = "integration-anna-demo"
BORIS_PASSWORD = "integration-boris-demo"
CSRF = "X-CSRF-Token"
SESSION_PATH = "/api/session"


@pytest.fixture
def buyer_database(test_engine):
    with Session(test_engine) as db:
        provision(db, ANNA_PASSWORD, BORIS_PASSWORD)
    return test_engine


@pytest.fixture
def browser(buyer_database):
    @contextmanager
    def open_browser(base_url="https://testserver", *, raise_server_exceptions=True):
        with TestClient(
            create_app(engine=buyer_database), base_url=base_url,
            raise_server_exceptions=raise_server_exceptions,
        ) as client:
            yield client

    return open_browser


def guest(client):
    response = client.get(SESSION_PATH)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["buyer"] is None
    return response.json()["csrf_token"]


def login(client, username):
    csrf = guest(client)
    response = client.post(
        SESSION_PATH,
        json={"username": username, "password": ANNA_PASSWORD if username == "anna" else BORIS_PASSWORD},
        headers={CSRF: csrf},
    )
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["csrf_token"] != csrf
    return response.json()["buyer"], {CSRF: response.json()["csrf_token"]}


def test_b07_two_buyers_logout_and_stale_cookie(browser, buyer_database):
    cookie = "__Host-goulash_session"
    with browser() as anna, browser() as boris, browser() as replay:
        anna_id, anna_headers = login(anna, "anna")
        boris_id, _ = login(boris, "boris")
        assert anna_id["display_name"] == "Анна"
        assert boris_id["display_name"] == "Борис"
        assert anna_id["id"] != boris_id["id"]
        stale = anna.cookies.get(cookie)
        record = anna.delete(SESSION_PATH, headers=anna_headers)
        assert record.status_code == 200
        assert record.json()["buyer"] is None
        assert record.json()["csrf_token"] != anna_headers[CSRF]
        replay.cookies.set(cookie, stale, domain="testserver.local", path="/")
        assert replay.delete(SESSION_PATH, headers=anna_headers).status_code == 403
        assert guest(replay)
        assert boris.get(SESSION_PATH).json()["buyer"] == boris_id
        with buyer_database.connect() as db:
            assert db.scalar(sa.select(sa.func.count()).select_from(buyer_sessions)) == 1
            assert db.scalar(sa.select(buyer_sessions.c.token_digest)) != boris.cookies.get(cookie)


def test_b07_cookie_csrf_validation_and_expiration(browser, buyer_database):
    with browser() as client:
        response = client.get(SESSION_PATH)
        cookie = response.headers["set-cookie"]
        assert "__Host-goulash_session=g." in cookie
        assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Secure" in cookie and "Path=/" in cookie
        body = {"username": "anna", "password": ANNA_PASSWORD}
        assert client.post(SESSION_PATH, json=body).status_code == 403
        assert client.post(SESSION_PATH, json=body, headers={CSRF: "z" * 64}).status_code == 403
        headers = {CSRF: response.json()["csrf_token"]}
        wrong = client.post(SESSION_PATH, json={**body, "password": "wrong"}, headers=headers)
        missing = client.post(SESSION_PATH, json={**body, "username": "absent"}, headers=headers)
        assert wrong.status_code == missing.status_code == 401
        assert wrong.json() == missing.json()
        invalid = client.post(SESSION_PATH, json={"password": ANNA_PASSWORD}, headers=headers)
        assert invalid.status_code == 422 and ANNA_PASSWORD not in invalid.text
        logged_in = client.post(SESSION_PATH, json=body, headers=headers)
        assert logged_in.status_code == 200
        assert client.delete(SESSION_PATH, headers=headers).status_code == 403
        with buyer_database.begin() as db:
            db.execute(buyer_sessions.update().values(expires_at=sa.func.now()))
        assert guest(client)
    with browser("http://testserver") as client:
        cookie = client.get(SESSION_PATH).headers["set-cookie"]
        assert cookie.startswith("goulash_session=g.")
        assert "HttpOnly" in cookie and "SameSite=lax" in cookie
        assert "Secure" not in cookie


def test_b07_demo_provision_preserves_identity_and_revokes_rotated_login(browser, buyer_database):
    with browser() as anna, browser() as boris:
        anna_id, _ = login(anna, "anna")
        boris_id, _ = login(boris, "boris")
        with Session(buyer_database) as db:
            provision(db, ANNA_PASSWORD, BORIS_PASSWORD)
        assert anna.get(SESSION_PATH).json()["buyer"] == anna_id
        rotated = ANNA_PASSWORD + "-rotated"
        with Session(buyer_database) as db:
            provision(db, rotated, BORIS_PASSWORD)
        new_csrf = guest(anna)
        response = anna.post(
            SESSION_PATH, json={"username": "anna", "password": rotated}, headers={CSRF: new_csrf}
        )
        assert response.status_code == 200 and response.json()["buyer"] == anna_id
        assert boris.get(SESSION_PATH).json()["buyer"] == boris_id
        with buyer_database.connect() as db:
            assert db.scalar(sa.select(sa.func.count()).select_from(buyers)) == 2
            hashes = list(db.scalars(sa.select(buyers.c.password_hash)))
            assert all(len(value) == 80 for value in hashes)
            assert all(rotated.encode() not in value and BORIS_PASSWORD.encode() not in value for value in hashes)


SELECTION_PATH = "/api/me/selection"
SUPPLIERS_PATH = "/api/suppliers"
CATEGORIES_PATH = "/api/categories"
CANDIDATES_PATH = "/api/candidates"


@pytest.fixture
def records(buyer_database):
    db = catalog_db
    verified_at = datetime(2026, 12, 3, 8, tzinfo=UTC)
    with Session(buyer_database) as session, session.begin():
        flour = db.Category(name="Мука", normalized_name="мука")
        sugar = db.Category(name="Сахар", normalized_name="сахар")
        city = db.Territory(code="ekaterinburg", name="Екатеринбург", kind="city")
        a = db.Company(name="Поставщик А", publication_status="published", verification_status="verified")
        b = db.Company(name="Поставщик Б", publication_status="published", verification_status="verified")
        flour_a = db.SupplierProduct(company=a, name="Мука пшеничная")
        sugar_a = db.SupplierProduct(company=a, name="Сахар-песок")
        flour_b = db.SupplierProduct(company=b, name="Мука пшеничная")
        east = db.Offer(supplier_product=flour_a, category=flour, warehouse="Восточный")
        west = db.Offer(supplier_product=flour_a, category=flour, warehouse="Западный")
        beet = db.Offer(supplier_product=sugar_a, category=sugar)
        other_flour = db.Offer(supplier_product=flour_b, category=flour)
        source = db.Source(code="control", adapter="fixture", kind="supplier", allowed_hosts=["a.example"], crawl_mode="manual")
        session.add_all((east, west, beet, other_flour, city, source))
        session.flush()
        binding = db.SourceBinding(
            source_id=source.id, offer_id=east.id, current_url="https://a.example/flour/east",
            last_success_at=verified_at,
        )
        rule = db.DeliveryRule(offer=east, territory=city, method="supplier_delivery")
        session.add_all((binding, rule))
        session.flush()
        fact = db.Fact(offer=east, delivery_rule_id=rule.id, kind="delivery_coverage", value=True)
        session.add(fact)
        session.flush()
        session.add(db.FactEvidence(
            fact_id=fact.id, source_binding_id=binding.id, url=binding.current_url, excerpt="Доставка по городу",
            observed_at=verified_at, adapter_version="test",
        ))
        return {
            "a": str(a.id), "b": str(b.id), "a_flour": str(flour_a.id), "a_sugar": str(sugar_a.id),
            "flour": str(flour.id), "east": str(east.id), "west": str(west.id), "beet": str(beet.id),
            "other_flour": str(other_flour.id),
        }


def selection_ids(response):
    body = response.json()
    assert response.status_code == 200, body
    assert response.headers["cache-control"] == "no-store"
    return {item["offer"]["id"] for group in body["groups"] for item in group["items"]}


def selection_item(offer_id):
    return f"{SELECTION_PATH}/items/{offer_id}"


def status_path(product_id):
    return f"/api/supplier-products/{product_id}/contact-status"


def comments_path(supplier_id):
    return f"{SUPPLIERS_PATH}/{supplier_id}/comments"


def test_i03_selection_is_idempotent_and_restored_in_another_session(browser, records, buyer_database):
    east, west = records["east"], records["west"]
    cases = (
        ("PUT", east, {east}), ("PUT", east, {east}), ("PUT", west, {east, west}),
        ("DELETE", east, {west}), ("DELETE", east, {west}), ("DELETE", west, set()),
    )
    with browser() as anna, browser() as another:
        _, headers = login(anna, "anna")
        login(another, "anna")
        for method, offer_id, expected in cases:
            result = anna.request(method, selection_item(offer_id), headers=headers)
            assert selection_ids(result) == expected
            assert result.json()["total_companies"] == bool(expected)
            assert result.json()["can_compare"] is False
            assert selection_ids(another.get(SELECTION_PATH)) == expected
            with buyer_database.connect() as db:
                assert {str(id_) for id_ in db.scalars(sa.select(selection_items.c.offer_id))} == expected


def test_i03_filters_and_comparison_use_companies_and_keep_offers(browser, records):
    with browser() as anna:
        _, headers = login(anna, "anna")
        for key, count in (("east", 1), ("beet", 1), ("other_flour", 2)):
            result = anna.put(selection_item(records[key]), headers=headers)
            assert result.status_code == 200
            assert result.json()["total_companies"] == count
        flour_filter = {"category_id": records["flour"]}
        compare = anna.get(SELECTION_PATH + "/compare", params=flour_filter)
        assert selection_ids(compare) == {records["east"], records["other_flour"]}
        assert compare.json()["can_compare"] is True

        confirmed = {**flour_filter, "territory_code": "ekaterinburg", "confirmed_delivery": True}
        filtered = anna.get(SELECTION_PATH, params=confirmed)
        assert selection_ids(filtered) == {records["east"]}
        assert filtered.json()["total_companies"] == 2 and filtered.json()["filtered_companies"] == 1
        blocked = anna.get(SELECTION_PATH + "/compare", params=confirmed)
        assert selection_ids(blocked) == set()
        assert blocked.json()["can_compare"] is False and blocked.json()["filtered_companies"] == 1

        removed = anna.delete(selection_item(records["beet"]), headers=headers)
        assert selection_ids(removed) == {records["east"], records["other_flour"]}


def test_i04_guest_foreign_selection_and_bad_requests(browser, records):
    east = records["east"]
    with browser() as anon, browser() as anna, browser() as boris:
        guest_headers = {CSRF: guest(anon)}
        assert anon.get(SELECTION_PATH).status_code == 401
        assert anon.get(SELECTION_PATH + "/compare").status_code == 401
        assert anon.put(selection_item(east), headers=guest_headers).status_code == 401
        assert anon.put(status_path(records["a_flour"]), json={"status": "in_contact"}, headers=guest_headers).status_code == 401

        anna_id, anna_headers = login(anna, "anna")
        _, boris_headers = login(boris, "boris")
        assert anna.put(selection_item(east), headers=boris_headers).status_code == 403
        assert anna.put(selection_item(str(uuid4())), headers=anna_headers).status_code == 404
        assert anna.put(selection_item("not-a-uuid"), headers=anna_headers).status_code == 422
        assert selection_ids(anna.put(selection_item(east), headers=anna_headers)) == {east}

        foreign = f"/api/buyers/{anna_id['id']}/selection"
        assert boris.get(foreign).status_code == 404
        assert boris.delete(f"{foreign}/items/{east}", headers=boris_headers).status_code == 404
        assert boris.get(SELECTION_PATH, params={"buyer_id": anna_id["id"]}).status_code == 422
        denied = boris.delete(selection_item(east), params={"buyer_id": anna_id["id"]}, headers=boris_headers)
        assert denied.status_code == 422
        assert selection_ids(boris.delete(selection_item(east), headers=boris_headers)) == set()
        assert selection_ids(anna.get(SELECTION_PATH)) == {east}


def test_i05_statuses_are_per_buyer_and_product_with_no_source_update(browser, records, buyer_database):
    flour = status_path(records["a_flour"])
    sugar = status_path(records["a_sugar"])
    card_path = f"{SUPPLIERS_PATH}/{records['a']}"

    def statuses(response):
        assert response.status_code == 200, response.text
        return {entry["product"]["id"]: entry["contact_status"] for entry in response.json()["products"]}

    with browser() as anna, browser() as boris, browser() as anon:
        _, anna_headers = login(anna, "anna")
        _, boris_headers = login(boris, "boris")
        original = anon.get(card_path)
        assert set(statuses(original).values()) == {None}
        updated_at = original.json()["supplier"]["updated_at"]
        assert updated_at is not None
        for state in ("not_contacted", "ready", "in_contact"):
            response = anna.put(flour, json={"status": state}, headers=anna_headers)
            assert response.status_code == 200 and response.json()["status"] == state
        assert anna.put(sugar, json={"status": "declined"}, headers=anna_headers).status_code == 200
        assert boris.put(flour, json={"status": "no_response"}, headers=boris_headers).status_code == 200
        assert anna.put(flour, json={"status": "bad"}, headers=anna_headers).status_code == 422
        assert anna.put(status_path(str(uuid4())), json={"status": "ready"}, headers=anna_headers).status_code == 404
        with buyer_database.connect() as db:
            before_repeat = db.execute(sa.select(contact_status_rows)).all()
        assert anna.put(flour, json={"status": "in_contact"}, headers=anna_headers).status_code == 200
        with buyer_database.connect() as db:
            assert set(db.execute(sa.select(contact_status_rows)).all()) == set(before_repeat)
            assert len(before_repeat) == 3

        anna_card = anna.get(card_path)
        assert statuses(anna_card) == {records["a_flour"]: "in_contact", records["a_sugar"]: "declined"}
        assert statuses(boris.get(card_path)) == {records["a_flour"]: "no_response", records["a_sugar"]: "not_contacted"}
        assert anna_card.json()["supplier"]["updated_at"] == updated_at
        assert anna_card.headers["cache-control"] == "no-store"

        for browser_, headers in ((anna, anna_headers), (boris, boris_headers)):
            browser_.put(selection_item(records["east"]), headers=headers)
        query = {"contact_status": "in_contact"}
        assert selection_ids(anna.get(SELECTION_PATH, params=query)) == {records["east"]}
        assert selection_ids(boris.get(SELECTION_PATH, params=query)) == set()


def test_i06_guest_comments_retry_counts_and_public_filter(browser, records, buyer_database):
    path = comments_path(records["a"])
    text = "Отправил запрос на 500 кг. Уточнить доставку."
    with browser() as anon, browser() as clean:
        headers = {CSRF: guest(anon), "Idempotency-Key": "note-1"}
        assert anon.post(path, json={"text": text}, headers={"Idempotency-Key": "note-1"}).status_code == 403
        created = anon.post(path, json={"text": text}, headers=headers)
        retry = anon.post(path, json={"text": text}, headers=headers)
        assert created.status_code == 201 and retry.status_code == 200
        assert created.json() == retry.json()
        assert created.json()["count"] == 1
        assert anon.post(path, json={"text": "Другой текст"}, headers=headers).status_code == 409
        fresh = anon.post(path, json={"text": text}, headers={**headers, "Idempotency-Key": "note-2"})
        assert fresh.status_code == 201 and fresh.json()["count"] == 2

        notes = clean.get(path).json()
        assert [row["text"] for row in notes["comments"]] == [text, text]
        assert len({row["id"] for row in notes["comments"]}) == notes["count"] == 2
        assert clean.get(comments_path(records["b"])).json() == {"comments": [], "count": 0}
        assert clean.get(f"{SUPPLIERS_PATH}/{records['a']}").json()["comment_count"] == 2
        filtered = clean.get(SUPPLIERS_PATH, params={"category_id": records["flour"], "has_comments": True})
        assert filtered.status_code == 200, filtered.text
        assert [(row["supplier"]["id"], row["comment_count"]) for row in filtered.json()["items"]] == [
            (records["a"], 2),
        ]
        with buyer_database.connect() as db:
            assert db.scalar(sa.select(sa.func.count()).select_from(public_comments)) == 2


def test_i06_comment_errors_and_shared_guest_rate_limit(browser, records):
    path = comments_path(records["a"])
    with browser() as anon, browser() as another:
        headers = {CSRF: guest(anon), "Idempotency-Key": "first"}
        blank = anon.post(path, json={"text": "  "}, headers=headers)
        assert blank.status_code == 422 and blank.json()["error"]["fields"][0]["field"] == "text"
        assert anon.post(path, json={"text": "х" * 601}, headers=headers).status_code == 422
        assert anon.post(path, json={"text": "х\u0000"}, headers=headers).status_code == 422
        assert anon.post(path, json={"text": "х"}, headers={CSRF: headers[CSRF]}).status_code == 422
        assert anon.post(comments_path(str(uuid4())), json={"text": "х"}, headers=headers).status_code == 404
        assert anon.post(path, json={"text": "х" * 600}, headers=headers).status_code == 201
        for index in range(1, COMMENT_RATE_LIMIT):
            result = anon.post(path, json={"text": "х"}, headers={**headers, "Idempotency-Key": f"note-{index}"})
            assert result.status_code == 201
        another_headers = {CSRF: guest(another), "Idempotency-Key": "new-guest"}
        limited = another.post(comments_path(records["b"]), json={"text": "х"}, headers=another_headers)
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "rate_limited"
        assert 0 < int(limited.headers["Retry-After"]) <= 60
        assert anon.post(path, json={"text": "х" * 600}, headers=headers).status_code == 200
        assert another.get(comments_path(records["b"])).json()["count"] == 0


def test_i07_category_race_candidate_idempotency_publicity_and_owner(browser, buyer_database):
    db = catalog_db
    with browser() as anna, browser() as boris, browser() as anon:
        anna_id, anna_headers = login(anna, "anna")
        boris_id, boris_headers = login(boris, "boris")
        guest_headers = {CSRF: guest(anon), "Idempotency-Key": "anon"}
        assert anon.post(CATEGORIES_PATH, json={"name": "Крупы"}, headers=guest_headers).status_code == 401
        assert anna.post(CATEGORIES_PATH, json={"name": " "}, headers=anna_headers).status_code == 422
        assert anna.post(CATEGORIES_PATH, json={"name": "К" * 81}, headers=anna_headers).status_code == 422
        gate = Barrier(2)

        def create_category(client, headers, name):
            gate.wait(timeout=10)
            return client.post(CATEGORIES_PATH, json={"name": name}, headers=headers)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(create_category, anna, anna_headers, "Ｋрупы  оптом")
            second = pool.submit(create_category, boris, boris_headers, "kРУПЫ оптом")
            first_response, second_response = first.result(), second.result()
        assert sorted((first_response.status_code, second_response.status_code)) == [201, 409]
        created, denied = sorted((first_response, second_response), key=lambda response: response.status_code)
        author, candidate_buyer, candidate_client, headers = (
            (anna_id, boris_id, boris, boris_headers) if first_response.status_code == 201
            else (boris_id, anna_id, anna, anna_headers)
        )
        category = created.json()
        category_id = category["id"]
        assert category["author"] == author
        assert denied.json()["error"]["fields"] == [{"field": "name", "code": "category_exists"}]
        assert category in anon.get(CATEGORIES_PATH).json()["items"]
        assert anon.get(SUPPLIERS_PATH, params={"category_id": category_id}).json() == {"items": []}

        body = {"name": "Ручной кандидат", "category_id": category_id}
        assert anon.post(CANDIDATES_PATH, json=body, headers=guest_headers).status_code == 401
        assert candidate_client.post(CANDIDATES_PATH, json=body, headers=headers).status_code == 422
        headers = {**headers, "Idempotency-Key": "candidate-once"}
        with ThreadPoolExecutor(max_workers=2) as pool:
            requests = [pool.submit(candidate_client.post, CANDIDATES_PATH, json=body, headers=headers) for _ in range(2)]
            candidate, retry = sorted((request.result() for request in requests), key=lambda response: response.status_code, reverse=True)
        assert candidate.status_code == 201, candidate.text
        assert retry.status_code == 200
        assert candidate.json() == retry.json()
        assert candidate_client.post(CANDIDATES_PATH, json={**body, "name": "Другое имя"}, headers=headers).status_code == 409
        result = candidate.json()
        assert result["selected"] is True
        assert result["supplier"]["verification"] == "unverified"
        assert result["supplier"]["source_url"] is None and result["supplier"]["updated_at"] is None
        assert result["supplier"]["author"] == candidate_buyer
        assert result["product"]["name"] is None and result["offer"]["delivery"] is None
        found = anon.get(SUPPLIERS_PATH, params={"category_id": category_id})
        assert [item["supplier"]["id"] for item in found.json()["items"]] == [result["supplier"]["id"]]
        card = anon.get(f"{SUPPLIERS_PATH}/{result['supplier']['id']}").json()
        assert card["supplier"] == result["supplier"]
        assert selection_ids(candidate_client.get(SELECTION_PATH)) == {result["offer"]["id"]}
        other = anna if candidate_client is boris else boris
        assert selection_ids(other.get(SELECTION_PATH)) == set()
        with buyer_database.connect() as connection:
            assert connection.scalar(sa.select(sa.func.count()).select_from(db.Category)) == 1
            assert connection.scalar(sa.select(sa.func.count()).select_from(db.ManualCandidate)) == 1
            assert connection.scalar(sa.select(sa.func.count()).select_from(db.Company)) == 1
            assert connection.scalar(sa.select(sa.func.count()).select_from(db.Offer)) == 1


def test_i07_manual_delivery_and_rejected_candidate_are_atomic(browser, records, buyer_database):
    db = catalog_db
    with browser() as boris, browser() as anon:
        buyer, headers = login(boris, "boris")
        headers["Idempotency-Key"] = "manual-delivery"
        body = {
            "name": "Ручная доставка", "category_id": records["flour"],
            "source_url": "https://candidate.example/sales",
            "contact": {"kind": "email", "value": "sales@candidate.example"},
            "delivery": {
                "territory_codes": ["ekaterinburg"], "tariff_text": "Уточнить по телефону",
                "dispatch_location": "Восточный склад", "schedule": "По будням",
                "lead_time": {"max": 24, "unit": "hour", "start": "payment", "end": "delivery"},
                "free_delivery_from": {"value": 20, "unit": "t"},
                "pickup_available": False,
            },
        }
        assert boris.post(CANDIDATES_PATH, json={**body, "name": "х" * 161}, headers=headers).status_code == 422
        assert boris.post(CANDIDATES_PATH, json={**body, "category_id": str(uuid4())}, headers=headers).status_code == 404
        assert boris.post(CANDIDATES_PATH, json={**body, "source_url": "javascript:alert(1)"}, headers=headers).status_code == 422
        bad_zone = {**body, "delivery": {"territory_codes": ["absent"]}}
        assert boris.post(CANDIDATES_PATH, json=bad_zone, headers=headers).status_code == 422
        assert selection_ids(boris.get(SELECTION_PATH)) == set()
        with buyer_database.connect() as connection:
            assert connection.scalar(sa.select(sa.func.count()).select_from(db.ManualCandidate)) == 0

        response = boris.post(CANDIDATES_PATH, json=body, headers=headers)
        assert response.status_code == 201, response.text
        result = response.json()
        assert result["supplier"]["refresh_available"] is False
        assert result["supplier"]["updated_at"] is None
        assert result["supplier"]["author"]["id"] == buyer["id"]
        delivery = result["offer"]["delivery"]
        assert delivery["territory_codes"] == ["ekaterinburg"]
        assert delivery["evidence"]["origin"] == "manual"
        assert delivery["tariff"]["text"] == "Уточнить по телефону"
        assert delivery["lead_time"]["max"] == 24
        assert delivery["lead_time"]["start"] == "payment"
        assert delivery["free_delivery_from"]["unit"] == "t"

        query = {"category_id": records["flour"], "territory_code": "ekaterinburg"}
        found = anon.get(SUPPLIERS_PATH, params=query).json()["items"]
        manual = next(item for item in found if item["supplier"]["id"] == result["supplier"]["id"])
        assert manual["assessment"]["delivery"] == "manual"
        assert manual["contact"]["href"] == "mailto:sales@candidate.example"
        confirmed = anon.get(SUPPLIERS_PATH, params={**query, "confirmed_delivery": True}).json()["items"]
        assert [item["supplier"]["id"] for item in confirmed] == [records["a"]]
        threshold = anon.get(SUPPLIERS_PATH, params={**query, "max_free_delivery": 20000})
        assert threshold.status_code == 200 and threshold.json()["items"] == []
        with buyer_database.connect() as connection:
            manual_facts = connection.execute(
                sa.select(db.Fact.kind, db.Fact.original_text, db.Fact.last_confirmed_at)
                .where(db.Fact.origin == "manual")
            ).all()
        assert ("delivery_tariff", "Уточнить по телефону", None) in manual_facts
        assert all(checked_at is None for _, _, checked_at in manual_facts)


def test_i07_candidate_rolls_back_if_selection_write_fails(browser, records, buyer_database, monkeypatch):
    def fail_after_staging(db, buyer_id, offer_id):
        assert db.get(catalog_db.Offer, offer_id) is not None
        assert db.scalar(sa.select(sa.func.count()).select_from(catalog_db.ManualCandidate)) == 1
        raise RuntimeError("Injected failure before adding the offer to the selection")

    with browser(raise_server_exceptions=False) as boris:
        _, headers = login(boris, "boris")
        headers["Idempotency-Key"] = "retry-after-rollback"
        body = {"name": "Кандидат после сбоя", "category_id": records["flour"]}
        with monkeypatch.context() as patch:
            patch.setattr(community_db, "stage_selection_item", fail_after_staging)
            assert boris.post(CANDIDATES_PATH, json=body, headers=headers).status_code == 500
        with buyer_database.connect() as db:
            assert db.scalar(sa.select(sa.func.count()).select_from(catalog_db.ManualCandidate)) == 0
            assert db.scalar(sa.select(sa.func.count()).select_from(catalog_db.Company)) == 2
            assert db.scalar(sa.select(sa.func.count()).select_from(catalog_db.Offer)) == 4
        assert selection_ids(boris.get(SELECTION_PATH)) == set()
        response = boris.post(CANDIDATES_PATH, json=body, headers=headers)
        assert response.status_code == 201 and response.json()["selected"] is True
