from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select

from goulash.application.import_catalog import Binding, Page, SourceError, SourceSpec
from goulash.infrastructure.postgres import catalog_models as db_models
from goulash.infrastructure.postgres.source_store import SourceStore
from goulash.infrastructure.sources.pilot import PILOT_ADAPTERS, PILOT_BINDINGS

PAGES = Path(__file__).parents[1] / "fixtures" / "sources" / "b05_pilot"
NAMES = ("torgmuka", "torgmuka-card", "zernoopt", "azalit")
START = datetime(2026, 12, 4, 10, tzinfo=UTC)


def fixture(index, at=START, transform=lambda content: content):
    spec, binding = PILOT_BINDINGS[index]
    html = transform((PAGES / (NAMES[index] + ".html")).read_text(encoding="utf-8"))
    adapter = PILOT_ADAPTERS[spec.adapter]
    return spec, adapter.parse(binding, Page(binding.url, html.encode(), at))


def persist(session, index, at=START, transform=lambda content: content):
    spec, snapshot = fixture(index, at, transform)
    with session.begin():
        return SourceStore(session, spec).persist(snapshot)


def count(session, model):
    return session.scalar(select(func.count()).select_from(model))


def latest_fact(session, offer_id, kind):
    return session.scalar(select(db_models.Fact).where(
        db_models.Fact.offer_id == offer_id, db_models.Fact.kind == kind,
        db_models.Fact.status.in_(("current", "disputed")),
    ))


def test_repeat_live_shaped_import_and_query_catalog(db, client):
    results = [persist(db, index) for index in range(4)]
    home, card, zerno, azalit = results
    assert home.company_created and home.offer_created
    assert card.company_id == home.company_id and card.offer_id == home.offer_id
    assert card.binding_id != home.binding_id and card.binding_created and not card.offer_created
    for index, result in enumerate(results):
        repeated = persist(db, index, START + timedelta(minutes=1))
        assert not repeated.company_created and not repeated.company_changed and not repeated.offer_created
        assert (repeated.company_id, repeated.offer_id, repeated.binding_id) == (
            result.company_id, result.offer_id, result.binding_id,
        )
    with db.begin():
        assert count(db, db_models.Company) == count(db, db_models.Offer) == 3
        assert count(db, db_models.SourceBinding) == 4
        registered = SourceStore(db).known_bindings(home.company_id)
        assert {binding.binding_id for binding in registered} == {home.binding_id, card.binding_id}
        assert latest_fact(db, home.offer_id, "minimum_order").last_confirmed_at == START + timedelta(minutes=1)
        category = db.scalar(select(db_models.Category.id))

    response = client.get("/api/suppliers", params={
        "category_id": str(category), "territory_code": "ekaterinburg", "quantity": 500, "quantity_unit": "kg",
    })
    assert response.status_code == 200
    rows = response.json()["items"]
    assert [row["supplier"]["id"] for row in rows] == [str(home.company_id), str(zerno.company_id)]
    first = rows[0]
    assert first["offer"]["id"] == str(home.offer_id)
    assert first["contact"]["href"] == "mailto:sales@torgmuka.ru"
    assert str(azalit.company_id) not in str(rows)


def test_u08_successful_removal_and_failure_preserve_history(db):
    result = persist(db, 2)
    at = START + timedelta(minutes=1)
    with db.begin():
        binding, = SourceStore(db).known_bindings(result.company_id)
        SourceStore(db).mark_failure(binding, at, SourceError("parse_error", "missing layout", http_status=200))
    with db.begin():
        row = db.get(db_models.SourceBinding, result.binding_id)
        assert (row.last_attempt_result, row.last_success_at) == ("parse_error", START)
        fact = latest_fact(db, result.offer_id, "price")
        assert fact.value == {"kind": "on_request"} and fact.last_confirmed_at == START

    removed = persist(db, 2, at + timedelta(minutes=1), lambda html: html.replace(", цена по запросу", ""))
    assert "price" in removed.withdrawn_facts and removed.company_changed
    with db.begin():
        assert latest_fact(db, result.offer_id, "price") is None
        history = db.scalar(select(db_models.Fact).where(db_models.Fact.kind == "price"))
        assert history.status == "withdrawn" and history.last_confirmed_at == START
        assert history.evidence[0].observed_at == START


def test_shared_offer_retains_peer_evidence_and_resolves_conflict(db):
    home = persist(db, 0)
    persist(db, 1)
    at = START + timedelta(minutes=1)
    disputed = persist(db, 0, at, lambda html: html.replace("250 кг", "300 кг"))
    assert "minimum_order" in disputed.changed_facts
    with db.begin():
        assert latest_fact(db, home.offer_id, "minimum_order").status == "disputed"
    restored = persist(db, 1, at, lambda html: html.replace("250 кг", "300 кг"))
    assert "minimum_order" in restored.changed_facts
    with db.begin():
        fact = latest_fact(db, home.offer_id, "minimum_order")
        assert fact.status == "current" and fact.value["value"] == "300"
    peer = persist(db, 0, at + timedelta(minutes=1), lambda html: html.replace("От 250 кг в ассортименте.", ""))
    assert "minimum_order" not in peer.withdrawn_facts
    with db.begin():
        assert latest_fact(db, home.offer_id, "minimum_order").last_confirmed_at == at


def test_cross_source_identifier_reuses_company_and_rejects_bad_identity(db):
    result = persist(db, 2)
    second = SourceSpec("second", "second", ("second.example",))
    _, snapshot = fixture(2, START + timedelta(minutes=1))
    url = "https://second.example/checked-supplier"
    same_company = replace(snapshot, binding=Binding(second.code, "known", url), page_url=url)
    with db.begin():
        found = SourceStore(db, second).persist(same_company)
    assert found.company_id == result.company_id and not found.company_created
    assert found.offer_id != result.offer_id and found.company_changed
    with pytest.raises(SourceError), db.begin():
        bad = replace(same_company, identifiers=(replace(snapshot.identifiers[0], value="0000000000"),))
        SourceStore(db, second).persist(replace(bad, observed_at=START + timedelta(minutes=2)))
    with db.begin():
        assert count(db, db_models.Company) == 1
        assert count(db, db_models.CompanyIdentifier) == 2


def test_transaction_is_owned_by_caller(db):
    spec, snapshot = fixture(0)
    transaction = db.begin()
    SourceStore(db, spec).persist(snapshot)
    transaction.rollback()
    with db.begin():
        assert count(db, db_models.Source) == count(db, db_models.Company) == count(db, db_models.Fact) == 0
