"""I08–I10 on PostgreSQL, FastAPI, and a controlled HTTP source."""

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread
from time import sleep
from urllib.error import HTTPError
from urllib.request import urlopen
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from goulash.application.import_catalog import (
    Binding, Observation, ObservedContact, Page, Snapshot, SourceError, SourceSpec, VerifiedIdentifier,
)
from goulash.application.merge import MergeConflict
from goulash.application.refresh import JobState
from goulash.bootstrap import create_session_factory
from goulash.infrastructure.postgres.catalog_models import Company, CompanyIdentifier, Fact, Source, SourceBinding
from goulash.infrastructure.postgres.jobs import PostgresRefreshJobs
from goulash.infrastructure.postgres.jobs_models import DedupReview, RefreshAttempt, RefreshJob, WeeklyDiscoverySource
from goulash.infrastructure.postgres.merge import PostgresCompanyMerge, record_review
from goulash.infrastructure.postgres.source_store import SourceStore
from goulash.infrastructure.postgres.weekly import PostgresWeeklyRuns, configure_discovery
from goulash.main import create_app
from goulash.management.demo_buyers import provision
from goulash.management.merge import main as operator
from goulash.worker import Worker, main as run_worker

SPEC = SourceSpec("fixture", "fixture", ("localhost",), kind="directory", crawl_mode="discovery")
ALT_SPEC = replace(SPEC, code="alternate")
CSRF = "X-CSRF-Token"
PASSWORDS = {"anna": "fixture-password-anna", "boris": "fixture-password-boris"}
INITIAL = datetime(2020, 12, 3, 10, tzinfo=UTC)
INN_A = "7707083893"
INN_OTHER = "7736050003"


class FixtureAdapter:
    def parse(self, binding, page):
        data = json.loads(page.text)
        if data["key"] != binding.external_key:
            raise SourceError("parse_error", "Wrong fixture key", http_status=200)
        facts = tuple(Observation(kind, value, f"{kind} {value}") for kind, value in data["facts"].items())
        identifiers = (VerifiedIdentifier("inn", data["inn"], f"ИНН {data['inn']}"),) if "inn" in data else ()
        return Snapshot(
            binding, page.url, page.observed_at, "fixture/1", data["name"], data["product"],
            "Сахар" if data["product"] == "Сахар" else "Мука",
            facts=facts, identifiers=identifiers,
            contacts=tuple(ObservedContact("phone", phone) for phone in data.get("phones", [])),
        )

    def discover(self, client, seeds, *, on_error=None):
        for seed in seeds:
            listing = json.loads(client.fetch(seed).text)
            for url in listing:
                try:
                    page = client.fetch(url)
                    key = json.loads(page.text)["key"]
                except SourceError as exc:
                    if on_error is None:
                        raise
                    on_error(url, exc)
                    continue
                yield Binding("fixture", key, page.url)


class LocalPageClient:
    """Transport for the loopback test server. Production HTTPS restrictions stay active."""

    def fetch(self, url):
        try:
            with urlopen(url, timeout=1) as response:
                return Page(response.url, response.read(), datetime.now(UTC))
        except HTTPError as exc:
            with exc:
                retry_header = exc.headers.get("Retry-After")
                retry_after = timedelta(seconds=int(retry_header)) if retry_header else None
                raise SourceError(
                    "http_status", "Fixture unavailable", http_status=exc.code, retry_after=retry_after,
                ) from exc


@pytest.fixture
def source_http():
    routes, hits = {}, []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            status, data, *optional_headers = routes.get(self.path, (404, {}))
            body = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            for name, value in (optional_headers[0] if optional_headers else {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", routes, hits
        finally:
            server.shutdown()
            thread.join(timeout=3)


def document(key, name, minimum=None, *, product="Мука пшеничная", inn=None, facts=None, phones=()):
    observed = facts if facts is not None else (
        {"minimum_order": {"value": str(minimum), "unit": "kg"}} if minimum is not None else {}
    )
    result = {"key": key, "name": name, "product": product, "facts": observed, "phones": list(phones)}
    if inn is not None:
        result["inn"] = inn
    return result


def seed(session, base, slug, data, spec=SPEC, *, primary_key=None):
    url = f"{base}/{slug}"
    binding = Binding(spec.code, data["key"], url)
    page = Page(url, json.dumps(data).encode(), INITIAL)
    snapshot = FixtureAdapter().parse(binding, page)
    return SourceStore(session, spec).persist(replace(snapshot, offer_binding_key=primary_key))


def worker_for(engine):
    return Worker(
        create_session_factory(engine), adapters={"fixture": FixtureAdapter()},
        client_factory=lambda _: LocalPageClient(),
    )


def csrf(client):
    return {CSRF: client.get("/api/session").json()["csrf_token"]}


def sign_in(client, name):
    response = client.post(
        "/api/session", json={"username": name, "password": PASSWORDS[name]}, headers=csrf(client),
    )
    assert response.status_code == 200, response.text
    return response.json()["buyer"]["id"], {CSRF: response.json()["csrf_token"]}


def selected(client):
    response = client.get("/api/me/selection")
    assert response.status_code == 200, response.text
    return {item["offer"]["id"] for group in response.json()["groups"] for item in group["items"]}


def product_statuses(client, supplier_id):
    response = client.get(f"/api/suppliers/{supplier_id}")
    assert response.status_code == 200, response.text
    return {item["product"]["id"]: item["contact_status"] for item in response.json()["products"]}


def get_minimum(session, offer_id):
    return session.scalar(sa.select(Fact).where(
        Fact.offer_id == offer_id, Fact.kind == "minimum_order", Fact.status == "current",
    ))


def run_due(worker, sessions):
    with sessions.begin() as session:
        session.execute(sa.update(RefreshJob).where(RefreshJob.state == JobState.QUEUED).values(
            available_at=sa.func.clock_timestamp(),
        ))
    return worker.run_once()


def elapse_cooldown(sessions, job_id):
    with sessions.begin() as session:
        session.get(RefreshJob, job_id).finished_at = datetime.now(UTC) - timedelta(minutes=2)


def test_i08_repeated_manual_refresh_and_partial_result(test_engine, client, source_http):
    base, routes, hits = source_http
    sessions = create_session_factory(test_engine)
    with sessions.begin() as session:
        a = seed(session, base, "a", document("a", "Компания А", 500))
        side = seed(
            session, base, "side",
            document("side", "Компания А", facts={"wholesale": True}), primary_key="a",
        )
        b = seed(session, base, "b", document("b", "Компания Б", 100), ALT_SPEC)

    routes.update({
        "/a": (200, document("a", "Компания А", 450)),
        "/side": (503, {}, {"Retry-After": "7"}),
    })
    endpoint = f"/api/suppliers/{a.company_id}/refresh"
    assert client.post(endpoint).status_code == 403
    headers = csrf(client)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = list(pool.map(lambda _: client.post(endpoint, headers=headers), range(2)))
    assert first.status_code == second.status_code == 202
    status_url = first.headers["location"]
    assert first.json() == second.json()
    assert first.json()["status"] == "queued"

    worker = worker_for(test_engine)
    with sessions.begin() as session:
        lease = PostgresRefreshJobs(session).claim()
        assert {target.id for target in lease.bindings} == {a.binding_id, side.binding_id}
    assert client.get(status_url).json()["status"] == "running"
    assert client.post(endpoint, headers=headers).json()["id"] == first.json()["id"]
    result = worker.collect(lease)
    assert worker.apply(lease, result) == JobState.QUEUED
    assert client.post(endpoint, headers=headers).json()["id"] == first.json()["id"]
    assert not worker.run_once()
    with sessions() as session:
        retry = session.get(RefreshJob, lease.job_id)
        assert retry.available_at - session.get(RefreshAttempt, lease.token).finished_at == timedelta(seconds=7)
        successful_at = get_minimum(session, a.offer_id).last_confirmed_at
        assert successful_at > INITIAL
        assert get_minimum(session, a.offer_id).value["value"] == "450"

    routes["/a"] = (503, {})
    assert run_due(worker, sessions)
    assert client.get(status_url).json()["status"] == "queued"
    assert run_due(worker, sessions)
    result = client.get(status_url).json()
    assert result["status"] == "partial"
    assert {item["status"] for item in result["sources"]} == {"succeeded", "failed"}
    assert next(item for item in result["sources"] if item["status"] == "failed")["error"] == {
        "code": "source_unavailable", "http_status": 503,
    }
    assert {item["kind"]: item["status"] for item in result["fact_outcomes"]} == {
        "minimum_order": "changed", "wholesale": "stale",
    }
    assert hits.count("/a") == 1 and hits.count("/side") == 3 and "/b" not in hits
    with sessions() as session:
        assert get_minimum(session, a.offer_id).value["value"] == "450"
        assert get_minimum(session, a.offer_id).last_confirmed_at == successful_at
        assert get_minimum(session, b.offer_id).last_confirmed_at == INITIAL
        assert session.get(SourceBinding, side.binding_id).last_success_at == INITIAL
        assert session.scalar(sa.select(sa.func.count()).select_from(RefreshJob)) == 1

    limited = client.post(endpoint, headers=headers)
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "refresh_rate_limited"
    assert 0 < int(limited.headers["Retry-After"]) <= 60
    assert limited.headers["Location"] == status_url
    with TestClient(create_app(engine=test_engine)) as another_guest:
        assert another_guest.post(endpoint, headers=csrf(another_guest)).status_code == 429

    elapse_cooldown(sessions, lease.job_id)
    routes["/side"] = (200, document("side", "Компания А", facts={"wholesale": True}))
    fresh = client.post(endpoint, headers=headers)
    assert fresh.status_code == 202
    assert fresh.json()["id"] != first.json()["id"]
    for _ in range(3):
        assert run_due(worker, sessions)
    assert client.get(fresh.headers["Location"]).json()["status"] == "partial"
    with sessions() as session:
        assert get_minimum(session, a.offer_id).value["value"] == "450"
        assert get_minimum(session, a.offer_id).last_confirmed_at == successful_at

    elapse_cooldown(sessions, UUID(fresh.json()["id"]))
    routes["/a"] = (200, document("a", "Компания А"))
    assert client.post(endpoint, headers=headers).status_code == 202
    assert worker.run_once()
    latest = client.get(f"/api/suppliers/{a.company_id}").json()["last_refresh"]
    result = client.get(f"/api/refresh-jobs/{latest['id']}").json()
    withdrawn = next(entry for entry in result["fact_outcomes"] if entry["kind"] == "minimum_order")
    assert withdrawn["status"] == "withdrawn" and withdrawn["previous"]["value"]["value"] == "450"


def test_i10_publication_rolls_back_and_expired_worker_cannot_write(test_engine, source_http, monkeypatch):
    base, routes, _ = source_http
    sessions = create_session_factory(test_engine)
    with sessions.begin() as session:
        a = seed(session, base, "a", document("a", "Компания А", 500))
        job = PostgresRefreshJobs(session).enqueue(a.company_id)
    with sessions.begin() as session:
        old = PostgresRefreshJobs(session).claim()

    worker = worker_for(test_engine)
    routes["/a"] = (200, document("a", "Компания А", 475))
    old_result = worker.collect(old)
    original_finish = PostgresRefreshJobs.finish

    def crash(*args, **kwargs):
        raise RuntimeError("interrupted after staging the observations")

    monkeypatch.setattr(PostgresRefreshJobs, "finish", crash)
    with pytest.raises(RuntimeError, match="interrupted"):
        worker.apply(old, old_result)
    with sessions.begin() as session:
        assert get_minimum(session, a.offer_id).value["value"] == "500"
        record = session.get(RefreshJob, job.id)
        assert record.state == JobState.RUNNING
        record.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)

    monkeypatch.setattr(PostgresRefreshJobs, "finish", original_finish)
    with sessions.begin() as session:
        new = PostgresRefreshJobs(session).claim()
        assert new.token != old.token
    routes["/a"] = (200, document("a", "Компания А", 450))
    assert worker.apply(new, worker.collect(new)) == JobState.SUCCEEDED
    assert worker.apply(old, old_result) is None
    with sessions() as session:
        assert session.get(RefreshAttempt, old.token).state == "expired"
        assert session.get(RefreshAttempt, new.token).state == "succeeded"
        assert get_minimum(session, a.offer_id).value["value"] == "450"


def test_i09_weekly_http_discovery_and_two_buyers(test_engine, source_http, monkeypatch, capsys):
    base, routes, hits = source_http
    sessions = create_session_factory(test_engine)
    with sessions.begin() as session:
        a = seed(session, base, "a", document("a", "Компания А", 500, inn=INN_A), ALT_SPEC)
        a_side = seed(
            session, base, "side",
            document("side", "Компания А", facts={"wholesale": True}), ALT_SPEC, primary_key="a",
        )
        other_product = seed(
            session, base, "a-sugar", document("a-sugar", "Компания А", inn=INN_A, product="Сахар"), ALT_SPEC,
        )
        other = seed(
            session, base, "b", document("b", "Компания Б", 100, phones=("+7 343 000-00-00",)), ALT_SPEC,
        )
        configure_discovery(session, SPEC, f"{base}/listing")
        source_id = session.scalar(sa.select(Source.id).where(Source.code == SPEC.code))
    with sessions() as session:
        provision(session, PASSWORDS["anna"], PASSWORDS["boris"])

    with (
        TestClient(create_app(engine=test_engine)) as anna,
        TestClient(create_app(engine=test_engine)) as boris,
        TestClient(create_app(engine=test_engine)) as guest,
    ):
        anna_id, anna_headers = sign_in(anna, "anna")
        boris_id, boris_headers = sign_in(boris, "boris")
        assert anna_id != boris_id
        for client, headers, offer, flour, sugar in (
            (anna, anna_headers, a.offer_id, "in_contact", "declined"),
            (boris, boris_headers, other_product.offer_id, "no_response", "ready"),
        ):
            assert client.put(f"/api/me/selection/items/{offer}", headers=headers).status_code == 200
            assert client.put(
                f"/api/supplier-products/{a.supplier_product_id}/contact-status",
                json={"status": flour}, headers=headers,
            ).status_code == 200
            assert client.put(
                f"/api/supplier-products/{other_product.supplier_product_id}/contact-status",
                json={"status": sugar}, headers=headers,
            ).status_code == 200

        category = anna.post("/api/categories", json={"name": "Крупа контрольная"}, headers=anna_headers)
        assert category.status_code == 201, category.text
        candidate = boris.post(
            "/api/candidates",
            json={"name": "Ручной кандидат", "category_id": category.json()["id"]},
            headers={**boris_headers, "Idempotency-Key": "weekly-candidate"},
        )
        assert candidate.status_code == 201, candidate.text
        candidate_id = candidate.json()["supplier"]["id"]
        comment_url = f"/api/suppliers/{a.company_id}/comments"
        note = anna.post(
            comment_url, json={"text": "Переговоры по 500 кг"},
            headers={**anna_headers, "Idempotency-Key": "weekly-note"},
        )
        assert note.status_code == 201, note.text
        before_selections = selected(anna), selected(boris)
        before_statuses = product_statuses(anna, a.company_id), product_statuses(boris, a.company_id)

        routes.update({
            "/a": (200, document("a", "Компания А", 450, inn=INN_A)),
            "/side": (503, {}),
            "/a-sugar": (200, document("a-sugar", "Компания А", inn=INN_A, product="Сахар")),
            "/b": (200, document("b", "Компания Б", 100, phones=("+7 343 000-00-00",))),
            "/listing": (
                200, [f"{base}/{slug}" for slug in ("broken", "duplicate", "new", "ambiguous", "weak-contact")],
            ),
            "/broken": (503, {}),
            "/duplicate": (200, document("a-alt", "Компания А из каталога", 450, inn=INN_A)),
            "/new": (200, document("new", "Новая компания", 150)),
            "/ambiguous": (200, document("maybe", "Компания Б", 100)),
            "/weak-contact": (200, document("weak", "Компания с похожим контактом", phones=("83430000000",))),
        })

        manual = anna.post(f"/api/suppliers/{a.company_id}/refresh", headers=anna_headers)
        manual_id = UUID(manual.json()["id"])
        with sessions.begin() as session:
            lease = PostgresRefreshJobs(session).claim()
            assert lease.job_id == manual_id

        worker = worker_for(test_engine)
        held_observation = worker.collect(lease)
        monkeypatch.setenv("GOULASH_DATABASE_URL", test_engine.url.render_as_string(hide_password=False))
        monkeypatch.setenv("GOULASH_PRODUCTCENTER_SEEDS", "")
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(run_worker, ["weekly", "--wait", "--timeout", "8"])
            for _ in range(50):
                with sessions() as session:
                    enqueued = session.scalar(sa.select(sa.func.count()).select_from(WeeklyDiscoverySource))
                    job = session.scalar(
                        sa.select(RefreshJob.id).where(RefreshJob.kind == "discovery").limit(1),
                    )
                if enqueued and job:
                    break
                sleep(0.02)
            else:
                pytest.fail("The weekly CLI did not enqueue discovery")
            assert worker.run_once()
            assert hits.count("/new") == hits.count("/duplicate") == 1
            assert worker.apply(lease, held_observation) == JobState.QUEUED
            for _ in range(12):
                if not run_due(worker, sessions):
                    break
            assert result.result(timeout=10) == 1
        output = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
        initial_run, first = output
        assert first["id"] == initial_run["id"]
        assert first["state"] == "partial"
        assert first["summary"]["merged_company_ids"] == [str(a.company_id)]
        assert first["summary"]["new_companies"] == 1
        assert first["summary"]["review_count"] == 2
        assert {error["url"] for error in first["summary"]["source_errors"]} == {f"{base}/side", f"{base}/broken"}
        assert hits.count("/new") == 1
        assert hits.count("/duplicate") == 2
        assert run_worker(["weekly", "--wait", "--timeout", "2"]) == 1
        assert {json.loads(line)["id"] for line in capsys.readouterr().out.splitlines()} == {first["id"]}

        assert operator(["list-pending"]) == 0
        pending = json.loads(capsys.readouterr().out)
        assert {entry["external_key"]: entry["reason"] for entry in pending} == {
            "maybe": "possible_duplicate", "weak": "possible_duplicate_contact",
        }
        confirm = ["merge", "--keep", str(other.company_id), "--source-id", str(source_id), "--external-key", "maybe"]
        assert operator(confirm) == operator(confirm) == 0
        capsys.readouterr()
        assert operator(["list-pending"]) == 0
        assert [row["external_key"] for row in json.loads(capsys.readouterr().out)] == ["weak"]

        routes["/weak-contact"] = (200, document("weak", "Компания без прежнего контакта"))
        assert run_worker(["weekly", "--new-run"]) == 0
        repeat_run = json.loads(capsys.readouterr().out)
        assert repeat_run["id"] != first["id"]
        for _ in range(12):
            if not run_due(worker, sessions):
                break
        with sessions() as session:
            repeated = PostgresWeeklyRuns(session).get(UUID(repeat_run["id"]))
            assert repeated.state == JobState.PARTIAL
            assert repeated.summary["new_companies"] == 0
            assert repeated.summary["merged_company_ids"] == [str(other.company_id)]
            assert get_minimum(session, a.offer_id).value["value"] == "450"
            assert session.get(SourceBinding, a_side.binding_id).last_success_at == INITIAL
            review = session.get(DedupReview, (source_id, "maybe"))
            assert review.resolved_company_id == other.company_id
            assert session.get(DedupReview, (source_id, "weak")).resolved_company_id is None
            assert session.scalar(sa.select(Company.id).where(
                Company.name == "Компания без прежнего контакта",
            )) is None

        assert (selected(anna), selected(boris)) == before_selections
        for actual, expected in zip(
            (product_statuses(anna, a.company_id), product_statuses(boris, a.company_id)), before_statuses, strict=True,
        ):
            assert {key: actual[key] for key in expected} == expected
        assert guest.get(comment_url).json()["comments"] == [note.json()["comment"]]
        assert guest.get(f"/api/suppliers/{candidate_id}").json()["supplier"]["author"]["id"] == boris_id
        assert any(
            row["id"] == category.json()["id"] and row["author"]["id"] == anna_id
            for row in guest.get("/api/categories").json()["items"]
        )
        flour_category = next(row["id"] for row in guest.get("/api/categories").json()["items"] if row["name"] == "Мука")
        search = guest.get("/api/suppliers", params={"category_id": flour_category})
        assert search.status_code == 200, search.text
        assert first["summary"]["new_company_ids"][0] in {row["supplier"]["id"] for row in search.json()["items"]}


def test_confirmed_merge_keeps_offer_and_comment_idempotency(test_engine, source_http, monkeypatch, capsys):
    base, _, _ = source_http
    sessions = create_session_factory(test_engine)
    with sessions.begin() as session:
        survivor = seed(session, base, "a", document("a", "Одна группа", 500, inn=INN_A))
        conflicting = seed(session, base, "b", document("b", "Одна группа", 500, inn=INN_OTHER))
        duplicate = seed(session, base, "duplicate", document("dup", "Дубликат", 500))
        source = session.get(SourceBinding, duplicate.binding_id).source_id
        record_review(session, source, "dup", "possible_duplicate")
    monkeypatch.setenv("GOULASH_DATABASE_URL", test_engine.url.render_as_string(hide_password=False))
    merge = ["merge", "--keep", str(survivor.company_id), "--duplicate"]
    assert operator([*merge, str(conflicting.company_id)]) == 1
    assert json.loads(capsys.readouterr().out) == {"error": "conflicting_inn"}

    with sessions() as session:
        assert session.get(Company, conflicting.company_id).merged_into_id is None
        assert session.get(CompanyIdentifier, ("inn", INN_OTHER)).company_id == conflicting.company_id
    with sessions() as session:
        provision(session, PASSWORDS["anna"], PASSWORDS["boris"])

    app = create_app(engine=test_engine)
    with TestClient(app) as alice:
        _, headers = sign_in(alice, "anna")
        assert alice.put(f"/api/me/selection/items/{duplicate.offer_id}", headers=headers).status_code == 200
        assert alice.put(
            f"/api/supplier-products/{duplicate.supplier_product_id}/contact-status",
            json={"status": "in_contact"}, headers=headers,
        ).status_code == 200
        headers["Idempotency-Key"] = "same-key"
        survivor_path = f"/api/suppliers/{survivor.company_id}"
        duplicate_path = f"/api/suppliers/{duplicate.company_id}"
        own = alice.post(f"{survivor_path}/comments", json={"text": "Первая запись"}, headers=headers)
        old = alice.post(f"{duplicate_path}/comments", json={"text": "Вторая запись"}, headers=headers)
        assert own.status_code == old.status_code == 201

        with sessions.begin() as session:
            active = PostgresRefreshJobs(session).enqueue(duplicate.company_id)
        with pytest.raises(MergeConflict, match="active_refresh"), sessions.begin() as session:
            PostgresCompanyMerge(session).merge(survivor.company_id, duplicate.company_id)
        with sessions.begin() as session:
            session.get(RefreshJob, active.id).state = JobState.FAILED

        commands = [*merge, str(duplicate.company_id), "--source-id", str(source), "--external-key", "dup"]
        merging, allow_merge = Event(), Event()
        merge_pids = []
        original_move = PostgresCompanyMerge._move_comments

        def held_move(self, company_id, duplicate_id):
            merge_pids.append(self.session.scalar(sa.select(sa.func.pg_backend_pid())))
            merging.set()
            assert allow_merge.wait(5)
            return original_move(self, company_id, duplicate_id)

        monkeypatch.setattr(PostgresCompanyMerge, "_move_comments", held_move)
        with ThreadPoolExecutor(max_workers=4) as pool:
            merging_request = pool.submit(operator, commands)
            try:
                assert merging.wait(3)
                posts = pool.submit(
                    alice.post, f"{duplicate_path}/comments", json={"text": "Запись в момент слияния"},
                    headers={**headers, "Idempotency-Key": "concurrent-note"},
                )
                selection = pool.submit(alice.put, f"/api/me/selection/items/{duplicate.offer_id}", headers=headers)
                status = pool.submit(
                    alice.put, f"/api/supplier-products/{duplicate.supplier_product_id}/contact-status",
                    json={"status": "ready"}, headers=headers,
                )
                for _ in range(60):
                    with sessions() as session:
                        blocked = session.scalar(sa.text(
                            "SELECT count(*) FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid))",
                        ), {"pid": merge_pids[0]})
                    if blocked == 3:
                        break
                    sleep(0.03)
                assert blocked == 3
            finally:
                allow_merge.set()
            assert merging_request.result(timeout=5) == 0
            assert posts.result(timeout=5).status_code == 201
            assert selection.result(timeout=5).status_code == 200
            assert status.result(timeout=5).status_code == 200
        assert operator(commands) == 0
        outputs = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
        assert [output["moved_products"] for output in outputs] == [1, 0]

        assert alice.get(duplicate_path, follow_redirects=False).status_code == 308
        assert alice.get(duplicate_path).json()["supplier"]["id"] == str(survivor.company_id)
        assert selected(alice) == {str(duplicate.offer_id)}
        assert product_statuses(alice, survivor.company_id)[str(duplicate.supplier_product_id)] == "ready"
        for path, text, original in (
            (survivor_path, "Первая запись", own), (duplicate_path, "Вторая запись", old),
        ):
            replay = alice.post(f"{path}/comments", json={"text": text}, headers=headers)
            assert replay.status_code == 200
            assert replay.json()["comment"] == original.json()["comment"]
            assert replay.json()["count"] == 3
        assert alice.get(f"{duplicate_path}/comments").json()["count"] == 3
