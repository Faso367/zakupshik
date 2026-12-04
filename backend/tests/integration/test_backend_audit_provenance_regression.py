"""Exercise the audit scenarios through the importer, catalog API, and refresh worker."""

from collections import Counter
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from goulash.application.import_catalog import Binding, DeliveryObservation, Observation, Snapshot, SourceSpec
from goulash.bootstrap import create_session_factory
from goulash.infrastructure.postgres import catalog_models as db_models
from goulash.infrastructure.postgres.jobs_models import RefreshAttempt
from goulash.infrastructure.postgres.source_store import SourceStore
from goulash.management.demo_buyers import provision

from test_b05_import import START, latest_fact, persist
from test_refresh_jobs import (
    INITIAL, PASSWORDS, csrf, document, elapse_cooldown, seed, sign_in, source_http, worker_for,
)


def test_catalog_reads_the_surviving_statement_and_only_hydrates_live_evidence(db, client):
    home = persist(db, 0)
    persist(db, 1)
    persist(db, 0, START + timedelta(minutes=1))
    persist(db, 0, START + timedelta(minutes=2), lambda html: html.replace("От 250 кг в ассортименте.", ""))
    with db.begin():
        category_id = db.get(db_models.Offer, home.offer_id).category_id
        fact = latest_fact(db, home.offer_id, "minimum_order")
        assert fact.last_confirmed_at == START
        assert len(fact.evidence) == 3
        db.add(db_models.Territory(code="kazan-test", name="Казань", kind="city"))

    expected_minimum = {
        "value": 250, "unit": "kg", "evidence": {
            "url": "https://torgmuka.ru/vizitka/", "quote": "от 250 кг", "observed_at": "2026-12-04T10:00:00Z",
        },
    }
    params = {"category_id": str(category_id)}
    path = f"/api/suppliers/{home.company_id}"
    card = client.get(path).json()["products"][0]["offers"][0]["offer"]
    assert card["minimum_order"] == expected_minimum
    assert client.get("/api/suppliers", params=params).json()["items"][0]["offer"]["minimum_order"] == expected_minimum

    loaded = Counter()
    observed_dates = []

    def record(_, model):
        loaded[type(model).__name__] += 1
        if isinstance(model, db_models.FactEvidence):
            observed_dates.append(model.observed_at)

    event.listen(Session, "loaded_as_persistent", record)
    try:
        impossible = client.get("/api/suppliers", params={
            **params, "confirmed_delivery": "true", "territory_code": "kazan-test",
        })
        assert impossible.status_code == 200 and impossible.json() == {"items": []}
        assert loaded.keys() == {"Territory"}
        loaded.clear()
        original = client.get("/api/suppliers", params=params)
        assert original.status_code == 200 and loaded["FactEvidence"] > 0
        original_counts = loaded.copy()
        with db.begin():
            fact = latest_fact(db, home.offer_id, "minimum_order")
            db.add_all(db_models.FactEvidence(
                fact_id=fact.id, source_binding_id=home.binding_id, url="https://torgmuka.ru/",
                excerpt="Архивная строка", adapter_version="archive/1", observed_at=START - timedelta(days=day),
            ) for day in range(1, 41))
        loaded.clear()
        repeated = client.get("/api/suppliers", params=params)
        assert repeated.json() == original.json()
        assert loaded == original_counts
        loaded.clear()
        observed_dates.clear()
        persist(db, 1, START + timedelta(minutes=3))
        assert observed_dates and min(observed_dates) >= START
    finally:
        event.remove(Session, "loaded_as_persistent", record)


def test_search_prefilter_keeps_a_pickup_only_minimum(db, client):
    source = SourceSpec("audit-pickup-minimum", "fixture", ("audit.example",))
    url = "https://audit.example/pickup-only"
    snapshot = Snapshot(
        Binding(source.code, "pickup-only", url), url, START, "fixture/1", "Поставщик", "Мука", "Мука",
        delivery=(DeliveryObservation(
            None, (Observation("pickup_minimum", {"value": "150", "unit": "kg"}, "Самовывоз от 150 кг"),),
            method="pickup",
        ),),
    )
    with db.begin():
        imported = SourceStore(db, source).persist(snapshot)
        category_id = db.get(db_models.Offer, imported.offer_id).category_id

    params = {"category_id": str(category_id), "minimum_unit": "kg"}
    for delivery in ({}, {"delivery": "pickup"}):
        response = client.get("/api/suppliers", params={**params, **delivery, "max_minimum": 150})
        assert response.status_code == 200
        item, = response.json()["items"]
        assert item["offer"]["id"] == str(imported.offer_id)
        assert item["offer"]["delivery"]["method"] == "pickup"
        assert item["offer"]["minimum_order"]["value"] == 150
        excluded = client.get("/api/suppliers", params={**params, **delivery, "max_minimum": 149})
        assert excluded.status_code == 200 and excluded.json() == {"items": []}


def test_dispute_reaches_refresh_search_card_and_comparison_then_resolves(test_engine, client, source_http):
    base, routes, _ = source_http
    sessions = create_session_factory(test_engine)
    primary, supporting = document("primary", "Поставщик А", 250), document("support", "Поставщик А", 250)
    with sessions.begin() as session:
        home = seed(session, base, "primary", primary)
        seed(session, base, "support", supporting, primary_key="primary")
        other = seed(session, base, "other", document("other", "Поставщик Б", 200))
        category_id = session.get(db_models.Offer, home.offer_id).category_id
    with sessions() as session:
        provision(session, PASSWORDS["anna"], PASSWORDS["boris"])
    _, session_headers = sign_in(client, "anna")
    for offer_id in (home.offer_id, other.offer_id):
        assert client.put(f"/api/me/selection/items/{offer_id}", headers=session_headers).is_success

    supplier_path = f"/api/suppliers/{home.company_id}"
    query = {"quantity": 260, "quantity_unit": "kg"}

    def results():
        card = client.get(supplier_path, params=query)
        search = client.get("/api/suppliers", params={**query, "category_id": str(category_id)})
        compare = client.get("/api/me/selection/compare", params=query)
        assert (card.status_code, search.status_code, compare.status_code) == (200, 200, 200)
        own_card = card.json()["products"][0]["offers"][0]
        own_search = next(row for row in search.json()["items"] if row["offer"]["id"] == str(home.offer_id))
        own_compare = next(
            row for group in compare.json()["groups"] for row in group["items"]
            if row["offer"]["id"] == str(home.offer_id)
        )
        return own_card, own_search, own_compare

    worker = worker_for(test_engine)

    def refresh():
        queued = client.post(f"{supplier_path}/refresh", headers=csrf(client))
        assert queued.status_code == 202, queued.text
        assert worker.run_once()
        result = client.get(queued.headers["Location"])
        assert result.status_code == 200
        return result.json()

    routes.update({"/primary": (200, primary), "/support": (200, document("support", "Поставщик А", 300))})
    job = refresh()
    assert job["status"] == "succeeded"
    outcomes = [item for item in job["fact_outcomes"] if item["kind"] == "minimum_order"]
    assert "withdrawn" not in {item["status"] for item in outcomes}
    disputed = [item for item in outcomes if item["status"] == "disputed"][-1]
    assert disputed["current_value"] is None and disputed["last_confirmed_at"] is None
    claims = disputed["disputed"]["claims"]
    assert [(claim["value"], claim["evidence"]["url"], claim["evidence"]["quote"]) for claim in claims] == [
        ({"value": "250", "unit": "kg"}, f"{base}/primary", "minimum_order {'value': '250', 'unit': 'kg'}"),
        ({"value": "300", "unit": "kg"}, f"{base}/support", "minimum_order {'value': '300', 'unit': 'kg'}"),
    ]
    assert all(datetime.fromisoformat(claim["evidence"]["observed_at"]) > INITIAL for claim in claims)
    for item in results():
        assert item["offer"]["disputed"] == [disputed["disputed"]]
        assert item["offer"]["minimum_order"] is None
        assert item["assessment"]["result"] == "clarify"

    elapse_cooldown(sessions, UUID(job["id"]))
    routes["/support"] = (200, supporting)
    resolved = refresh()
    changed = next(item for item in resolved["fact_outcomes"] if item["status"] == "changed")
    assert changed["current_value"] == {"value": "250", "unit": "kg"}
    quote = changed["evidence"]
    assert quote["quote"] == "minimum_order {'value': '250', 'unit': 'kg'}"
    assert datetime.fromisoformat(quote["observed_at"]) == datetime.fromisoformat(changed["last_confirmed_at"])
    for item in results():
        assert "disputed" not in item["offer"]
        assert item["offer"]["minimum_order"]["value"] == 250
        assert item["assessment"]["result"] == "eligible"

    # Replay an older attempt shape through the real GET endpoint.
    with sessions.begin() as session:
        attempt = session.scalar(select(RefreshAttempt).where(RefreshAttempt.job_id == UUID(resolved["id"])))
        old_results = [{**source, "facts": [dict(outcome) for outcome in source["facts"]]} for source in attempt.results]
        for source in old_results:
            for outcome in source["facts"]:
                outcome.pop("disputed", None)
                for field in ("current", "previous"):
                    if outcome[field] is not None:
                        outcome[field] = {key: value for key, value in outcome[field].items() if key != "evidence"}
        attempt.results = old_results
    replay = client.get(f"/api/refresh-jobs/{resolved['id']}")
    assert replay.status_code == 200
    old = next(item for item in replay.json()["fact_outcomes"] if item["status"] == "changed")
    assert old["current_value"] == changed["current_value"] and "evidence" not in old
