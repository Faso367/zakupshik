"""I02: source observation, persisted facts and network-free public reads."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from sqlalchemy import event, func, select, update
from sqlalchemy.orm import Session

from goulash.application.catalog import Catalog, CatalogFilters
from goulash.application.import_catalog import Page, SourceError, prepare_import
from goulash.bootstrap import create_session_factory
from goulash.infrastructure.postgres import catalog_models as db
from goulash.infrastructure.postgres.catalog_read import PostgresCatalogReader
from goulash.infrastructure.postgres.jobs import MAX_ATTEMPTS, PUBLIC_REFRESH_COOLDOWN
from goulash.infrastructure.postgres.jobs_models import RefreshJob
from goulash.infrastructure.postgres.source_store import SourceStore
from goulash.infrastructure.sources.http import HttpClient
from goulash.infrastructure.sources.pilot import PILOT_ADAPTERS, PILOT_BINDINGS
from goulash.worker import Worker

PAGES = Path(__file__).resolve().parents[1] / "fixtures" / "sources" / "b05_pilot"
CAPTURED_AT = datetime(2026, 12, 4, 8, tzinfo=UTC)
FILES = ("torgmuka.html", "torgmuka-card.html", "zernoopt.html", "azalit.html")


class CapturedPages:
    def __init__(self):
        self.open = True
        self.requests = []
        self.failed_urls = set()
        self.observed_at = CAPTURED_AT
        self.paths = {
            binding.url: PAGES / filename
            for (_, binding), filename in zip(PILOT_BINDINGS, FILES, strict=True)
        }

    def fetch(self, url: str) -> Page:
        self.requests.append(url)
        assert self.open, "the source went offline after import"
        if url in self.failed_urls:
            raise SourceError(
                "http_status", "Controlled HTTP 503", http_status=503, retry_after=timedelta(seconds=30),
            )
        return Page(url, self.paths[url].read_bytes(), self.observed_at)


def _import_pilot(engine, pages):
    imports = []
    for spec, binding in PILOT_BINDINGS:
        snapshot = prepare_import(binding, pages, PILOT_ADAPTERS[spec.adapter])
        with Session(engine) as session, session.begin():
            imports.append(SourceStore(session, spec).persist(snapshot))
    return imports


def test_i02_imported_pilot_card_and_contact_without_source_access(client, test_engine, monkeypatch):
    pages = CapturedPages()
    imports = _import_pilot(test_engine, pages)
    assert len(pages.requests) == 4
    pages.open = False
    online_requests = []

    def offline(self, url, *args, **kwargs):
        online_requests.append(url)
        raise AssertionError("Catalog attempted to reach a source")

    monkeypatch.setattr(HttpClient, "fetch", offline)
    first, same_offer, office_only, exceeds = imports
    assert (first.company_id, first.offer_id) == (same_offer.company_id, same_offer.offer_id)
    with Session(test_engine) as session, session.begin():
        flour_id = session.scalar(select(db.Category.id).where(db.Category.normalized_name == "мука"))
        empty = db.Category(name="Крупы", normalized_name="крупы")
        session.add(empty)
        session.flush()
        empty_id = empty.id

    geography = client.get("/api/territories")
    assert geography.status_code == 200
    areas = {item["code"]: item for item in geography.json()["items"]}
    assert areas["ekaterinburg"]["parent_code"] == "sverdlovsk-oblast"
    assert areas["sverdlovsk-oblast"]["parent_code"] == "ru"
    query = {"territory_code": areas["ekaterinburg"]["code"], "quantity": 500, "quantity_unit": "kg"}
    result = client.get("/api/suppliers", params={"category_id": str(flour_id), **query})
    assert result.status_code == 200
    matches = result.json()["items"]
    assert [row["offer"]["id"] for row in matches] == [str(first.offer_id), str(office_only.offer_id)]
    confirmed, unclear = matches
    assert confirmed["assessment"] == {"result": "eligible", "minimum": "matches", "delivery": "confirmed"}
    assert confirmed["offer"]["minimum_order"]["value"] == 250
    assert confirmed["offer"]["minimum_order"]["unit"] == "kg"
    assert confirmed["offer"]["minimum_order"]["evidence"]["url"].startswith("https://torgmuka.ru/")
    assert confirmed["offer"]["delivery"]["evidence"]["url"] == "https://torgmuka.ru/"
    assert unclear["assessment"] == {"result": "clarify", "minimum": "unknown", "delivery": "unknown"}

    card_response = client.get(f"/api/suppliers/{first.company_id}", params=query)
    assert card_response.status_code == 200
    card = card_response.json()
    assert card["products"][0]["offers"][0]["offer"] == confirmed["offer"]
    assert card["contact"] == confirmed["contact"]
    assert card["contact"]["href"].startswith(("tel:", "mailto:"))

    office_card = client.get(f"/api/suppliers/{office_only.company_id}", params=query).json()
    assert "Екатеринбург" in office_card["office_address"]["text"]
    assert office_card["products"][0]["offers"][0]["offer"]["delivery"] is None

    known_exceeds = client.get(f"/api/suppliers/{exceeds.company_id}", params=query).json()
    wrong_offer = known_exceeds["products"][0]["offers"][0]
    assert wrong_offer["offer"]["minimum_order"]["value"] == 5000
    assert wrong_offer["assessment"]["minimum"] == "exceeds"
    assert wrong_offer["assessment"]["result"] == "ineligible"

    empty = client.get("/api/suppliers", params={"category_id": str(empty_id), **query})
    assert empty.status_code == 200
    assert empty.json() == {"items": []}
    assert len(pages.requests) == 4
    assert online_requests == []


def test_primary_reimport_moves_offer_to_new_category(client, test_engine):
    pages = CapturedPages()
    first, *_ = _import_pilot(test_engine, pages)
    pages.observed_at += timedelta(days=1)
    for index, (spec, binding) in enumerate(PILOT_BINDINGS[:2]):
        snapshot = prepare_import(binding, pages, PILOT_ADAPTERS[spec.adapter])
        with Session(test_engine) as session, session.begin():
            updated = SourceStore(session, spec).persist(replace(snapshot, category_name=("Крупы", "Сахар")[index]))
            assert updated.offer_id == first.offer_id
            if index == 0:
                assert updated.company_changed
    categories = {c["name"]: c["id"] for c in client.get("/api/categories").json()["items"]}
    for name in ("Мука", "Крупы"):
        result = client.get("/api/suppliers", params={"category_id": categories[name]})
        assert result.status_code == 200
        assert (str(first.offer_id) in {row["offer"]["id"] for row in result.json()["items"]}) == (name == "Крупы")


def test_selection_loads_only_requested_offer_rows(test_engine):
    with Session(test_engine) as session, session.begin():
        flour = db.Category(name="Мука", normalized_name="мука")
        offers = [
            db.Offer(
                category=flour, supplier_product=db.SupplierProduct(
                    company=db.Company(name=f"Поставщик {i}", publication_status="published"),
                ),
            )
            for i in range(110)
        ]
        session.add_all(offers)
        session.flush()
        selected = {offers[i].id for i in (0, 100)}

    with Session(test_engine) as session:
        loaded = []

        def track_offer(_session, model):
            if isinstance(model, db.Offer):
                loaded.append(model.id)

        event.listen(session, "loaded_as_persistent", track_offer)
        reader = PostgresCatalogReader(session)
        view = Catalog(reader).selection(selected, CatalogFilters(), buyer_id=UUID(int=10))
        assert set(loaded) == selected
        assert len(loaded) == len(selected)
        assert {item.row.offer.id for item in view.items} == selected
        assert view.total_companies == view.filtered_companies == 2
        assert view.can_compare


def test_catalog_latest_refresh_after_real_worker_full_and_partial_failures(client, test_engine):
    pages = CapturedPages()
    first, supporting, other_company, _ = _import_pilot(test_engine, pages)
    assert first.company_id == supporting.company_id
    supplier_url = f"/api/suppliers/{first.company_id}"
    query = {"territory_code": "ekaterinburg", "quantity": 500, "quantity_unit": "kg"}
    csrf = client.get("/api/session").json()["csrf_token"]
    worker = Worker(create_session_factory(test_engine), client_factory=lambda _source: pages)

    def card(path=supplier_url):
        response = client.get(path, params=query)
        assert response.status_code == 200
        return response.json()

    def queue():
        response = client.post(f"{supplier_url}/refresh", headers={"X-CSRF-Token": csrf})
        assert response.status_code == 202
        return response.json()["id"]

    def finish_with_retries(job_id):
        queued_summary = {"id": job_id, "status": "queued", "finished_at": None}
        assert card()["last_refresh"] == queued_summary
        for attempt in range(1, MAX_ATTEMPTS + 1):
            assert worker.run_once()
            if attempt == MAX_ATTEMPTS:
                break
            assert client.get(f"/api/refresh-jobs/{job_id}").json()["status"] == "queued"
            assert card()["last_refresh"] == queued_summary
            previous_requests = len(pages.requests)
            assert not worker.run_once()
            assert len(pages.requests) == previous_requests
            # Make this job due only after verifying that its retry time is in the future.
            with Session(test_engine) as session, session.begin():
                due = session.execute(
                    update(RefreshJob)
                    .where(
                        RefreshJob.id == UUID(job_id),
                        RefreshJob.state == "queued",
                        RefreshJob.available_at > func.clock_timestamp(),
                    )
                    .values(available_at=func.clock_timestamp())
                )
                assert due.rowcount == 1

    before = card()
    other_url = f"/api/suppliers/{other_company.company_id}"
    untouched = card(other_url)
    primary_url, supporting_url = (binding.url for _, binding in PILOT_BINDINGS[:2])
    pages.requests.clear()
    pages.failed_urls = {primary_url, supporting_url}
    full_id = queue()
    finish_with_retries(full_id)

    full = card()
    full_job = client.get(f"/api/refresh-jobs/{full_id}").json()
    assert full_job["status"] == "failed"
    assert pages.requests.count(primary_url) == pages.requests.count(supporting_url) == MAX_ATTEMPTS
    assert {row["error"]["http_status"] for row in full_job["sources"]} == {503}
    assert full["last_refresh"]["id"] == full_id
    assert full["last_refresh"]["status"] == "failed"
    assert datetime.fromisoformat(full["last_refresh"]["finished_at"]) == datetime.fromisoformat(full_job["finished_at"])
    assert full["supplier"]["updated_at"] == before["supplier"]["updated_at"]
    assert full["products"] == before["products"]

    cooldown = client.post(f"{supplier_url}/refresh", headers={"X-CSRF-Token": csrf})
    assert cooldown.status_code == 429
    assert cooldown.json()["error"]["code"] == "refresh_rate_limited"
    assert cooldown.headers["Location"] == f"/api/refresh-jobs/{full_id}"
    assert 0 < int(cooldown.headers["Retry-After"]) <= PUBLIC_REFRESH_COOLDOWN.total_seconds()
    assert card()["last_refresh"] == full["last_refresh"]
    with Session(test_engine) as session, session.begin():
        session.execute(
            update(RefreshJob)
            .where(RefreshJob.id == UUID(full_id))
            .values(finished_at=func.clock_timestamp() - PUBLIC_REFRESH_COOLDOWN - timedelta(seconds=1))
        )

    pages.requests.clear()
    pages.failed_urls = {primary_url}
    pages.observed_at = CAPTURED_AT + timedelta(hours=1)
    partial_id = queue()
    assert partial_id != full_id
    finish_with_retries(partial_id)
    assert pages.requests.count(primary_url) == MAX_ATTEMPTS
    assert pages.requests.count(supporting_url) == 1
    partial = card()
    partial_job = client.get(f"/api/refresh-jobs/{partial_id}").json()
    assert partial_job["status"] == "partial"
    assert {row["status"] for row in partial_job["sources"]} == {"succeeded", "failed"}
    assert partial["last_refresh"]["id"] == partial_id
    assert partial["last_refresh"]["status"] == "partial"
    assert datetime.fromisoformat(partial["last_refresh"]["finished_at"]) == datetime.fromisoformat(
        partial_job["finished_at"]
    )
    assert datetime.fromisoformat(partial["supplier"]["updated_at"]) == pages.observed_at
    old_offer = before["products"][0]["offers"][0]["offer"]
    new_offer = partial["products"][0]["offers"][0]["offer"]
    assert old_offer["delivery"] == new_offer["delivery"]
    assert datetime.fromisoformat(new_offer["minimum_order"]["evidence"]["observed_at"]) == pages.observed_at
    assert card(other_url) == untouched
    assert set(pages.requests) == {primary_url, supporting_url}
