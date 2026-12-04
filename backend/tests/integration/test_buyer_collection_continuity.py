"""B11's HTTP acceptance path for data owned by buyers and guests."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from email.message import Message
from threading import Barrier, Event
from urllib.parse import urljoin, urlsplit
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from goulash.application.import_catalog import (
    Binding,
    Observation,
    Page,
    Snapshot,
    SourceSpec,
    VerifiedIdentifier,
    persist_import,
)
from goulash.application.merge import merge_companies
from goulash.application.refresh import JobState
from goulash.bootstrap import create_session_factory
from goulash.infrastructure.postgres.catalog_models import Company, ManualCandidate, Offer, Source, SupplierProduct
from goulash.infrastructure.postgres.catalog_read import PostgresCatalogReader
from goulash.infrastructure.postgres.comments import PostgresCommentStore
from goulash.infrastructure.postgres.community import PostgresCommunityStore
from goulash.infrastructure.postgres.jobs import PostgresRefreshJobs
from goulash.infrastructure.postgres.jobs_models import RefreshJob, WeeklyDiscoverySource
from goulash.infrastructure.postgres.merge import PostgresCompanyMerge
from goulash.infrastructure.postgres.source_store import SourceStore
from goulash.infrastructure.postgres.weekly import PostgresWeeklyRuns
from goulash.infrastructure.sources.http import HttpClient
from goulash.main import create_app
from goulash.management.demo_buyers import provision
from goulash.worker import Worker

API = "/api"
CATEGORY = "Контрольные продукты"
KNOWN_IDENTITY = "1234567894"  # Synthetic INN with a valid check digit.
SEED_DATE = datetime(2020, 1, 1, tzinfo=UTC)
PRIMARY = SourceSpec("continuity-primary", "continuity", ("primary.example",))
SECONDARY = SourceSpec("continuity-secondary", "continuity", ("secondary.example",), crawl_mode="discovery")
FLOUR = "https://primary.example/flour"
SUGAR = "https://primary.example/sugar"
UNRELATED = "https://primary.example/neighbor"
DIRECTORY = "https://secondary.example/list"
DUPLICATE = "https://secondary.example/same-buyer-supplier"
NEW = "https://secondary.example/new-supplier"


def _snapshot(binding, page):
    data = json.loads(page.text.removeprefix("<pre>").removesuffix("</pre>"))
    identifier = data.get("inn")
    return Snapshot(
        binding=binding,
        page_url=page.url,
        observed_at=page.observed_at,
        adapter_version="continuity-fixture",
        company_name=data["company"],
        product_name=data["product"],
        category_name=CATEGORY,
        facts=(Observation("minimum_order", {"value": str(data["minimum"]), "unit": "kg"}, page.text),),
        identifiers=(VerifiedIdentifier("inn", identifier, page.text),) if identifier else (),
    )


class ControlledAdapter:
    parse = staticmethod(_snapshot)

    def discover(self, client, seeds, *, on_error=None):
        for seed in seeds:
            paths = json.loads(client.fetch(seed).text.removeprefix("<pre>").removesuffix("</pre>"))
            for path in paths:
                yield Binding(SECONDARY.code, path, urljoin(seed, path))


def _body(record):
    return f"<pre>{json.dumps(record, ensure_ascii=False)}</pre>".encode()


class ControlledHttp(HttpClient):
    def __init__(self, source, pages, requests):
        super().__init__(source.allowed_hosts, min_interval=0)
        self.pages = pages
        self.requests = requests

    def _exchange(self, host, path, deadline, limit):
        headers = Message()
        if path == "/robots.txt":
            headers["Content-Type"] = "text/plain; charset=utf-8"
            return 200, headers, b"User-agent: *\nAllow: /\n"
        headers["Content-Type"] = "text/html; charset=utf-8"
        url = f"https://{host}{path}"
        self.requests.append(url)
        record = self.pages[url]
        return (record, headers, b"") if isinstance(record, int) else (200, headers, _body(record))


def _json(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def _client(engine):
    return TestClient(create_app(engine=engine), base_url="https://testserver")


def _buyer(client, username):
    csrf = _json(client.get(f"{API}/session"))["csrf_token"]
    result = _json(client.post(
        f"{API}/session", headers={"X-CSRF-Token": csrf},
        json={"username": username, "password": f"continuity-{username}-password"},
    ))
    return result["buyer"], {"X-CSRF-Token": result["csrf_token"]}


def _offer(card, offer_id):
    return next(
        entry["offer"] for product in card["products"] for entry in product["offers"]
        if entry["offer"]["id"] == str(offer_id)
    )


def _read_buyer_data(buyer, expected_buyer, supplier, statuses, chosen, note_ids):
    assert _json(buyer.get(f"{API}/session"))["buyer"] == expected_buyer
    card_response = buyer.get(f"{API}/suppliers/{supplier}")
    card = _json(card_response)
    assert card_response.headers["cache-control"] == "no-store"
    assert card["supplier"]["id"] == str(supplier)
    actual_statuses = {
        row["product"]["id"]: row["contact_status"]
        for row in card["products"] if row["product"]["id"] in statuses
    }
    assert actual_statuses == statuses

    selection_response = buyer.get(f"{API}/me/selection")
    selection = _json(selection_response)
    assert selection_response.headers["cache-control"] == "no-store"
    assert selection["total_companies"] == selection["filtered_companies"] == len(chosen)
    assert {
        group["supplier"]["id"]: {item["offer"]["id"] for item in group["items"]}
        for group in selection["groups"]
    } == chosen
    selected_for_card = chosen.get(str(supplier), set())
    assert {
        entry["offer"]["id"] for product in card["products"] for entry in product["offers"] if entry["selected"]
    } == selected_for_card

    comments = _json(buyer.get(f"{API}/suppliers/{supplier}/comments"))
    assert comments["count"] == card["comment_count"] == len(note_ids)
    assert {note["id"]: note["text"] for note in comments["comments"]} == note_ids
    return card


def _drain_week(worker, sessions, key):
    with sessions.begin() as db:
        run = PostgresWeeklyRuns(db).start(run_key=key)
    for _ in range(24):
        if not worker.run_once():
            break
    else:
        pytest.fail("The controlled weekly run did not drain its finite queue")
    with sessions.begin() as db:
        store = PostgresWeeklyRuns(db)
        result = store.get(run.id)
        assert result.state == JobState.PARTIAL
        assert store.start(run_key=key) == result
    return result


@pytest.mark.parametrize("sugar_first", [False, True], ids=["flour-first", "sugar-first"])
def test_http_buyer_data_survives_manual_retry_weekly_discovery_and_confirmed_merge(
    test_engine, monkeypatch, sugar_first,
):
    bindings = PostgresRefreshJobs.bindings

    def ordered_bindings(store, company_id, binding_ids=None):
        return tuple(sorted(bindings(store, company_id, binding_ids), key=lambda item: item.url, reverse=sugar_first))

    monkeypatch.setattr(PostgresRefreshJobs, "bindings", ordered_bindings)
    sessions = create_session_factory(test_engine)
    flour_page = {"company": "Проверяемый поставщик", "product": "Мука", "minimum": 500, "inn": KNOWN_IDENTITY}
    sugar_page = {**flour_page, "product": "Сахар", "minimum": 200}
    neighbor_page = {"company": "Соседняя компания", "product": "Овёс", "minimum": 80}

    with sessions() as db:
        provision(db, "continuity-anna-password", "continuity-boris-password")
    with _client(test_engine) as anna, _client(test_engine) as boris, _client(test_engine) as guest:
        anna_id, anna_headers = _buyer(anna, "anna")
        boris_id, boris_headers = _buyer(boris, "boris")
        guest_headers = {"X-CSRF-Token": _json(guest.get(f"{API}/session"))["csrf_token"]}
        category = _json(anna.post(f"{API}/categories", json={"name": CATEGORY}, headers=anna_headers), 201)
        category_id = category["id"]

        with sessions.begin() as db:
            store = SourceStore(db, PRIMARY)
            seeded = []
            for url, page in ((FLOUR, flour_page), (SUGAR, sugar_page), (UNRELATED, neighbor_page)):
                seeded.append(persist_import(store, _snapshot(
                    Binding(PRIMARY.code, urlsplit(url).path, url), Page(url, _body(page), SEED_DATE),
                )))
            flour, sugar, neighbor = seeded
            source = Source(
                code=SECONDARY.code, adapter=SECONDARY.adapter, kind=SECONDARY.kind,
                crawl_mode=SECONDARY.crawl_mode, allowed_hosts=list(SECONDARY.allowed_hosts),
            )
            db.add(source)
            db.flush()
            db.add(WeeklyDiscoverySource(source_id=source.id, url=DIRECTORY))
        assert flour.company_id == sugar.company_id
        known = flour.company_id
        known_path = f"{API}/suppliers/{known}"
        neighbor_path = f"{API}/suppliers/{neighbor.company_id}"
        candidate_body = {"name": "Кандидат Бориса", "category_id": category_id}
        candidate_headers = {**boris_headers, "Idempotency-Key": "candidate-continuity"}
        candidate = _json(boris.post(f"{API}/candidates", json=candidate_body, headers=candidate_headers), 201)
        candidate_company = candidate["supplier"]["id"]
        candidate_offer = candidate["offer"]["id"]
        candidate_product = candidate["product"]["id"]
        old_path = f"{API}/suppliers/{candidate_company}"
        assert _json(anna.get(old_path))["supplier"]["author"]["id"] == boris_id["id"]

        anna_statuses = {str(flour.supplier_product_id): "in_contact", str(sugar.supplier_product_id): "declined"}
        boris_statuses = {str(flour.supplier_product_id): "no_response", str(sugar.supplier_product_id): "ready"}
        for client, headers, statuses in ((anna, anna_headers, anna_statuses), (boris, boris_headers, boris_statuses)):
            for product_id, status in statuses.items():
                _json(client.put(f"{API}/supplier-products/{product_id}/contact-status", json={"status": status}, headers=headers))
        for client, headers, offers in ((anna, anna_headers, (flour.offer_id, sugar.offer_id)), (boris, boris_headers, (flour.offer_id,))):
            for offer_id in offers:
                _json(client.put(f"{API}/me/selection/items/{offer_id}", headers=headers))

        known_text, moved_text = "Уточнить стоимость доставки.", "Проверить фасовку кандидата."
        public_note = _json(guest.post(
            f"{known_path}/comments", json={"text": known_text},
            headers={**guest_headers, "Idempotency-Key": "known-note"},
        ), 201)["comment"]
        moved_note = _json(guest.post(
            f"{old_path}/comments", json={"text": moved_text},
            headers={**guest_headers, "Idempotency-Key": "candidate-note"},
        ), 201)["comment"]
        known_notes = {public_note["id"]: known_text}
        anna_choices = {str(known): {str(flour.offer_id), str(sugar.offer_id)}}
        boris_choices = {str(known): {str(flour.offer_id)}, candidate_company: {candidate_offer}}

        def check_buyers(notes=known_notes):
            cards = []
            for buyer, buyer_id, statuses, choices in (
                (anna, anna_id, anna_statuses, anna_choices), (boris, boris_id, boris_statuses, boris_choices),
            ):
                cards.append(_read_buyer_data(buyer, buyer_id, known, statuses, choices, notes))
                categories = _json(buyer.get(f"{API}/categories"))["items"]
                assert next(item for item in categories if item["id"] == category_id) == category
                assert _json(buyer.get(old_path))["supplier"]["author"]["id"] == boris_id["id"]
                if candidate_company in boris_choices:
                    assert _json(buyer.get(f"{old_path}/comments"))["comments"] == [moved_note]
            public_card = _json(guest.get(known_path))
            assert all(
                row["contact_status"] is None and all(offer["selected"] is None for offer in row["offers"])
                for row in public_card["products"]
            )
            return cards

        baseline, _ = check_buyers()
        old_sugar = _offer(baseline, sugar.offer_id)["minimum_order"]
        old_flour = _offer(baseline, flour.offer_id)["minimum_order"]
        baseline_neighbor = _json(guest.get(neighbor_path))
        pages = {FLOUR: {**flour_page, "minimum": 450}, SUGAR: 404, UNRELATED: neighbor_page}
        requests = []
        worker = Worker(
            sessions, adapters={"continuity": ControlledAdapter()},
            client_factory=lambda source: ControlledHttp(source, pages, requests),
        )

        assert anna.post(f"{known_path}/refresh", headers=boris_headers).status_code == 403
        refresh_requests_ready = Barrier(2)

        def request_refresh(client, headers):
            refresh_requests_ready.wait(timeout=10)
            return _json(client.post(f"{known_path}/refresh", headers=headers), 202)["id"]

        with ThreadPoolExecutor(max_workers=2) as pool:
            one = pool.submit(request_refresh, anna, anna_headers)
            two = pool.submit(request_refresh, boris, boris_headers)
            job_id = one.result()
            assert two.result() == job_id

        def stop_before_job_result(store, job, results, **kwargs):
            by_url = {item.url: item for item in results}
            assert by_url[FLOUR].changed, by_url
            assert by_url[SUGAR].http_status == 404, by_url
            raise RuntimeError("controlled failure after applying facts")

        with monkeypatch.context() as patch:
            patch.setattr(PostgresRefreshJobs, "finish", stop_before_job_result)
            with pytest.raises(RuntimeError, match="controlled failure after applying facts"):
                worker.run_once()
        job_path = f"{API}/refresh-jobs/{job_id}"
        assert _json(anna.get(job_path))["status"] == "running"
        for card in check_buyers():
            assert _offer(card, flour.offer_id)["minimum_order"] == old_flour
            assert _offer(card, sugar.offer_id)["minimum_order"] == old_sugar

        with sessions.begin() as db:
            # Recover a crashed worker's lease without waiting for wall-clock expiry.
            job = db.get_one(RefreshJob, UUID(job_id))
            job.lease_expires_at = job.started_at - timedelta(seconds=1)
        assert worker.run_once()
        manual = _json(boris.get(job_path))
        assert manual["status"] == "partial"
        failures = {source["url"]: source for source in manual["sources"] if source["status"] == "failed"}
        assert set(failures) == {SUGAR} and failures[SUGAR]["error"]["http_status"] == 404
        assert set(requests) == {FLOUR, SUGAR}
        for card in check_buyers():
            minimum = _offer(card, flour.offer_id)["minimum_order"]
            assert minimum["value"] == 450
            assert minimum["evidence"]["observed_at"] > old_flour["evidence"]["observed_at"]
            assert _offer(card, sugar.offer_id)["minimum_order"] == old_sugar
        assert _json(guest.get(neighbor_path)) == baseline_neighbor

        pages.update({
            FLOUR: {**flour_page, "minimum": 400},
            DIRECTORY: [urlsplit(DUPLICATE).path, urlsplit(NEW).path],
            DUPLICATE: {**flour_page, "minimum": 425},
            NEW: {"company": "Новая компания", "product": "Рожь", "minimum": 50},
        })
        weekly = _drain_week(worker, sessions, "continuity-week")
        assert len(weekly.summary["new_company_ids"]) == 1
        new_company = weekly.summary["new_company_ids"][0]
        assert weekly.summary["merged_company_ids"] == [str(known)]
        assert weekly.summary["source_errors"]
        weekly_cards = check_buyers()
        for card in weekly_cards:
            assert _offer(card, flour.offer_id)["minimum_order"]["value"] == 400
            assert _offer(card, sugar.offer_id)["minimum_order"] == old_sugar
            assert card["last_refresh"]["status"] == "partial"
        new_card = _json(guest.get(f"{API}/suppliers/{new_company}"))
        new_product = new_card["products"][0]
        new_offer = new_product["offers"][0]["offer"]["id"]
        duplicate_offers = {
            entry["offer"]["id"] for row in weekly_cards[0]["products"] for entry in row["offers"]
        } - {str(flour.offer_id), str(sugar.offer_id)}
        assert len(duplicate_offers) == 1

        rerun = _drain_week(worker, sessions, "continuity-week-repeat")
        assert rerun.summary["new_company_ids"] == rerun.summary["merged_company_ids"] == []
        replayed_product = _json(guest.get(f"{API}/suppliers/{new_company}"))["products"][0]
        assert replayed_product["product"]["id"] == new_product["product"]["id"]
        assert replayed_product["offers"][0]["offer"]["id"] == new_offer
        for card in check_buyers():
            assert duplicate_offers.issubset({entry["offer"]["id"] for row in card["products"] for entry in row["offers"]})

        with sessions.begin() as db:
            store = PostgresCompanyMerge(db)
            assert merge_companies(store, known, UUID(candidate_company)).moved_products == 1
            assert merge_companies(store, known, UUID(candidate_company)).moved_products == 0
        boris_choices[str(known)].update(boris_choices.pop(candidate_company))
        for client in (anna, boris, guest):
            redirect = client.get(old_path, follow_redirects=False)
            assert redirect.status_code == 308
            assert urljoin(str(redirect.request.url), redirect.headers["location"]) == f"https://testserver{known_path}"
        for card in check_buyers({**known_notes, moved_note["id"]: moved_text}):
            assert card["supplier"]["author"]["id"] == boris_id["id"]
            assert any(row["product"]["id"] == candidate_product for row in card["products"])
            assert _offer(card, UUID(candidate_offer))["id"] == candidate_offer
        retry = _json(boris.post(f"{API}/candidates", json=candidate_body, headers=candidate_headers))
        assert retry["supplier"]["id"] == str(known) and retry["offer"]["id"] == candidate_offer
        ids = {
            item["supplier"]["id"] for item in _json(guest.get(
                f"{API}/suppliers", params={"category_id": category_id},
            ))["items"]
        }
        assert ids == {str(known), str(neighbor.company_id), new_company}


def _comment_on(client, company, headers, key, message):
    return client.post(
        f"{API}/suppliers/{company}/comments",
        headers={**headers, "Idempotency-Key": key}, json={"text": message},
    )


def test_http_comment_accepted_during_merge_remains_public(test_engine, monkeypatch):
    sessions = create_session_factory(test_engine)
    with sessions.begin() as db:
        survivor = Company(name="Основная карточка", publication_status="published")
        duplicate = Company(name="Дубликат", publication_status="published")
        db.add_all((survivor, duplicate))
        db.flush()
        survivor_id, duplicate_id = survivor.id, duplicate.id

    ready_to_insert, merge_attempt_finished = Event(), Event()
    check_rate = PostgresCommentStore._check_rate

    def pause_before_insert(store, rate_actor):
        check_rate(store, rate_actor)
        ready_to_insert.set()
        assert merge_attempt_finished.wait(timeout=10)

    def merge_during_post():
        try:
            assert ready_to_insert.wait(timeout=10)
            with sessions.begin() as db:
                db.execute(text("SET LOCAL lock_timeout = '1s'"))
                merge_companies(PostgresCompanyMerge(db), survivor_id, duplicate_id)
            return True
        except DBAPIError as exc:
            # When posting holds a company lock, merge must wait until the response commits.
            if getattr(exc.orig, "sqlstate", None) != "55P03":
                raise
            return False
        finally:
            merge_attempt_finished.set()

    with _client(test_engine) as guest:
        headers = {"X-CSRF-Token": _json(guest.get(f"{API}/session"))["csrf_token"]}
        with monkeypatch.context() as patch:
            patch.setattr(PostgresCommentStore, "_check_rate", pause_before_insert)
            with ThreadPoolExecutor(max_workers=1) as pool:
                merge = pool.submit(merge_during_post)
                posted = _comment_on(guest, duplicate_id, headers, "racing-note", "Заметка во время слияния")
                merged = merge.result(timeout=12)
        if not merged:
            with sessions.begin() as db:
                merge_companies(PostgresCompanyMerge(db), survivor_id, duplicate_id)
        if posted.status_code in (404, 409):
            assert merged
            posted = _comment_on(guest, survivor_id, headers, "racing-note", "Заметка во время слияния")
        note = _json(posted, 201)["comment"]
        surviving = _json(guest.get(f"{API}/suppliers/{survivor_id}/comments"))
        assert surviving == {"comments": [note], "count": 1}


def test_http_candidate_retries_preserve_their_own_author_after_merge(test_engine):
    sessions = create_session_factory(test_engine)
    with sessions() as db:
        provision(db, "continuity-anna-password", "continuity-boris-password")
    with _client(test_engine) as anna, _client(test_engine) as boris, _client(test_engine) as guest:
        anna_id, anna_headers = _buyer(anna, "anna")
        boris_id, boris_headers = _buyer(boris, "boris")
        category = _json(anna.post(f"{API}/categories", json={"name": CATEGORY}, headers=anna_headers), 201)
        first_body = {"name": "Запись Анны", "category_id": category["id"]}
        second_body = {"name": "Запись Бориса", "category_id": category["id"]}
        anna_headers["Idempotency-Key"] = boris_headers["Idempotency-Key"] = "candidate"
        first = _json(anna.post(f"{API}/candidates", json=first_body, headers=anna_headers), 201)
        second = _json(boris.post(f"{API}/candidates", json=second_body, headers=boris_headers), 201)
        assert first["supplier"]["author"]["id"] == anna_id["id"]
        assert second["supplier"]["author"]["id"] == boris_id["id"]
        survivor, duplicate = UUID(first["supplier"]["id"]), UUID(second["supplier"]["id"])
        with sessions.begin() as db:
            merge_companies(PostgresCompanyMerge(db), survivor, duplicate)
            authors = dict(db.execute(select(ManualCandidate.offer_id, ManualCandidate.author_id)).all())
        assert {str(offer): str(author) for offer, author in authors.items()} == {
            first["offer"]["id"]: anna_id["id"], second["offer"]["id"]: boris_id["id"],
        }
        public = _json(guest.get(f"{API}/suppliers/{duplicate}"))
        assert public["supplier"]["id"] == str(survivor)
        assert _offer(public, first["offer"]["id"])["author"] == anna_id
        assert _offer(public, second["offer"]["id"])["author"] == boris_id
        for client, headers, body, original, buyer in (
            (anna, anna_headers, first_body, first, anna_id),
            (boris, boris_headers, second_body, second, boris_id),
        ):
            retry = _json(client.post(f"{API}/candidates", json=body, headers=headers))
            assert retry["supplier"]["id"] == str(survivor)
            assert retry["offer"]["id"] == original["offer"]["id"]
            assert retry["product"]["id"] == original["product"]["id"]
            assert retry["supplier"]["author"]["id"] == buyer["id"]
            assert retry["offer"]["author"] == buyer


def test_http_candidate_response_survives_merge_after_commit(test_engine, monkeypatch):
    sessions = create_session_factory(test_engine)
    with sessions() as db:
        provision(db, "continuity-anna-password", "continuity-boris-password")
    with sessions.begin() as db:
        survivor = Company(name="Основная карточка", publication_status="published")
        db.add(survivor)
        db.flush()
        survivor_id = survivor.id

    save_candidate = PostgresCommunityStore.save_candidate

    def merge_after_commit(store, *args, **kwargs):
        created = save_candidate(store, *args, **kwargs)
        assert created.created
        with sessions.begin() as db:
            merge_companies(PostgresCompanyMerge(db), survivor_id, created.supplier_id)
        return created

    with _client(test_engine) as anna:
        buyer, headers = _buyer(anna, "anna")
        category = _json(anna.post(f"{API}/categories", json={"name": CATEGORY}, headers=headers), 201)
        body = {"name": "Кандидат в момент слияния", "category_id": category["id"]}
        headers["Idempotency-Key"] = "post-commit-merge"
        with monkeypatch.context() as patch:
            patch.setattr(PostgresCommunityStore, "save_candidate", merge_after_commit)
            response = anna.post(f"{API}/candidates", json=body, headers=headers)
        retry = _json(anna.post(f"{API}/candidates", json=body, headers=headers))
        assert retry["supplier"]["id"] == str(survivor_id)
        assert retry["supplier"]["author"]["id"] == buyer["id"]
        assert retry["offer"]["author"] == buyer
        assert retry["selected"] is True
        assert response.history == []
        assert _json(response, 201) == retry


def test_http_candidate_response_keeps_one_supplier_during_read(test_engine, monkeypatch):
    sessions = create_session_factory(test_engine)
    with sessions() as db:
        provision(db, "continuity-anna-password", "continuity-boris-password")
    with sessions.begin() as db:
        survivor = Company(name="Основная карточка", publication_status="published")
        db.add(survivor)
        db.flush()
        survivor_id = survivor.id

    read_offers = PostgresCatalogReader.offers
    merge_attempted = False

    def try_merge_during_read(reader, *, category_id=None, offer_ids=None):
        nonlocal merge_attempted
        assert offer_ids is not None and len(offer_ids) == 1
        offer_id = next(iter(offer_ids))
        with pytest.raises(DBAPIError) as error, sessions.begin() as db:
            db.execute(text("SET LOCAL lock_timeout = '500ms'"))
            duplicate_id = db.scalars(
                select(SupplierProduct.company_id).join(Offer, Offer.supplier_product_id == SupplierProduct.id)
                .where(Offer.id == offer_id)
            ).one()
            merge_companies(PostgresCompanyMerge(db), survivor_id, duplicate_id)
        assert error.value.orig.sqlstate == "55P03"
        merge_attempted = True
        return read_offers(reader, category_id=category_id, offer_ids=offer_ids)

    with _client(test_engine) as anna:
        buyer, headers = _buyer(anna, "anna")
        category = _json(anna.post(f"{API}/categories", json={"name": CATEGORY}, headers=headers), 201)
        body = {"name": "Кандидат в открытой транзакции", "category_id": category["id"]}
        headers["Idempotency-Key"] = "merge-during-read"
        with monkeypatch.context() as patch:
            patch.setattr(PostgresCatalogReader, "offers", try_merge_during_read)
            created = _json(anna.post(f"{API}/candidates", json=body, headers=headers), 201)
        assert merge_attempted
        assert created["offer"]["author"] == buyer
        assert created["supplier"]["id"] == created["product"]["supplier_id"]

        with sessions.begin() as db:
            merge_companies(PostgresCompanyMerge(db), survivor_id, UUID(created["supplier"]["id"]))
        retry = _json(anna.post(f"{API}/candidates", json=body, headers=headers))
        assert retry["supplier"]["id"] == retry["product"]["supplier_id"] == str(survivor_id)
        assert retry["offer"] == created["offer"]
