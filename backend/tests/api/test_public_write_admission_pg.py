"""Public login and manual refresh through FastAPI and independent PostgreSQL connections."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from threading import Barrier, Lock
from uuid import uuid4

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from goulash.application import session as auth
from goulash.application.import_catalog import Binding, Page, Snapshot, SourceSpec
from goulash.application.refresh import JobState
from goulash.bootstrap import create_db_engine, create_session_factory
from goulash.infrastructure.postgres import jobs as job_storage, session as auth_storage
from goulash.infrastructure.postgres.jobs_models import RefreshJob
from goulash.infrastructure.postgres.rate_limits import CLEANUP_BATCH_SIZE, rate_limit_windows
from goulash.infrastructure.postgres.source_store import SourceStore
from goulash.infrastructure.postgres.weekly import PostgresWeeklyRuns
from goulash.main import create_app
from goulash.management.demo_buyers import provision
from goulash.worker import Worker

ANNA_PASSWORD = "public-admission-anna"
BORIS_PASSWORD = "public-admission-boris"
SESSION_URL = "/api/session"
SPEC = SourceSpec("admission", "admission", ("fixtures.example",), kind="company", crawl_mode="profile")


@pytest.fixture
def independent_engine(test_engine):
    engine = create_db_engine(test_engine.url)
    try:
        yield engine
    finally:
        engine.dispose()


def browser(engine, address):
    return TestClient(create_app(engine=engine), client=(address, 12345))


def csrf(client):
    return {"X-CSRF-Token": client.get(SESSION_URL).json()["csrf_token"]}


def login(client, username, password, **headers):
    return client.post(
        SESSION_URL, json={"username": username, "password": password}, headers={**csrf(client), **headers},
    )


def refresh(client, company_id):
    return client.post(f"/api/suppliers/{company_id}/refresh", headers=csrf(client))


def simultaneous_posts(cases):
    """Start independent apps first, then release their writes together."""
    with ExitStack() as stack:
        requests = []
        for engine, address, path, body in cases:
            client = stack.enter_context(browser(engine, address))
            # FastAPI resolves included routes lazily. Build them in each test
            # app before exercising independent requests in one Python process.
            client.app.openapi()
            requests.append((client, path, body, csrf(client)))
        barrier = Barrier(len(requests), timeout=10)

        def send(request):
            client, path, body, headers = request
            barrier.wait()
            return client.post(path, json=body, headers=headers)

        with ThreadPoolExecutor(max_workers=len(requests)) as pool:
            return list(pool.map(send, requests))


def assert_limited(response, code, max_wait):
    assert response.status_code == 429, response.text
    assert response.json()["error"]["code"] == code
    assert response.headers["Cache-Control"] == "no-store"
    assert 0 < int(response.headers["Retry-After"]) <= max_wait


def expire_windows(engine):
    with engine.begin() as connection:
        connection.execute(rate_limit_windows.update().values(
            expires_at=sa.func.clock_timestamp() - timedelta(seconds=1),
        ))


def test_login_counts_rejected_attempts_before_scrypt_and_recovers(test_engine, monkeypatch):
    monkeypatch.setattr(auth_storage, "LOGIN_CLIENT_ATTEMPTS", 2)
    monkeypatch.setattr(auth_storage, "LOGIN_ACCOUNT_ATTEMPTS", 2)
    sessions = create_session_factory(test_engine)
    with sessions() as session:
        provision(session, ANNA_PASSWORD, BORIS_PASSWORD)
    calls = []
    verify = auth.verify_password

    def observe_verification(password, hashed):
        calls.append(len(hashed))
        return verify(password, hashed)

    monkeypatch.setattr(auth, "verify_password", observe_verification)
    with (
        browser(test_engine, "192.0.2.1") as first,
        browser(test_engine, "192.0.2.2") as second,
        browser(test_engine, "192.0.2.3") as third,
        browser(test_engine, "::ffff:192.0.2.1") as new_cookie,
    ):
        assert first.post(SESSION_URL, json={"username": "anna", "password": ANNA_PASSWORD}).status_code == 403
        wrong = login(first, "anna", "wrong")
        assert wrong.status_code == login(second, "anna", "wrong").status_code == 401
        exhausted_account = login(third, "ANNA", ANNA_PASSWORD)
        assert_limited(exhausted_account, "login_rate_limited", 300)
        assert "Set-Cookie" not in exhausted_account.headers
        missing = login(first, "unknown", "wrong")
        assert missing.status_code == 401 and missing.json() == wrong.json()
        exhausted_client = login(new_cookie, "boris", BORIS_PASSWORD, **{"X-Forwarded-For": "192.0.2.99"})
        assert_limited(exhausted_client, "login_rate_limited", 300)
        assert exhausted_client.json() == exhausted_account.json()
        assert calls == [80, 80, 80]
        with test_engine.connect() as connection:
            windows = connection.execute(sa.select(rate_limit_windows)).all()
        assert sorted((row.scope, row.attempts) for row in windows) == sorted([
            ("login_client", 3), ("login_client", 1), ("login_client", 1),
            ("login_account", 3), ("login_account", 1), ("login_account", 1),
        ])
        assert all(len(row.subject) == 32 for row in windows)

        expire_windows(test_engine)
        restored = login(first, "anna", ANNA_PASSWORD)
        assert restored.status_code == 200 and restored.json()["buyer"]["display_name"] == "Анна"
        assert len(calls) == 4
        with test_engine.connect() as connection:
            assert connection.scalars(sa.select(rate_limit_windows.c.attempts)).all() == [1, 1]


@pytest.mark.parametrize("scope", ["login_client", "login_account"])
def test_login_admission_is_atomic_between_apps(test_engine, independent_engine, monkeypatch, scope):
    monkeypatch.setattr(auth_storage, "LOGIN_CLIENT_ATTEMPTS", 2 if scope == "login_client" else 10)
    monkeypatch.setattr(auth_storage, "LOGIN_ACCOUNT_ATTEMPTS", 2 if scope == "login_account" else 10)
    lock = Lock()
    calls = []

    def reject_password(*_):
        with lock:
            calls.append(1)
        return False

    monkeypatch.setattr(auth, "verify_password", reject_password)

    cases = []
    for index in range(6):
        engine = test_engine if index % 2 == 0 else independent_engine
        address = "2001:db8:0:1::" if scope == "login_client" else "2001:db8:0:"
        address += str(index + 1) if scope == "login_client" else f"{index + 1}::1"
        username = f"unknown-{index}" if scope == "login_client" else "unknown"
        cases.append((engine, address, SESSION_URL, {"username": username, "password": "wrong"}))
    results = simultaneous_posts(cases)
    assert sorted(response.status_code for response in results) == [401, 401, 429, 429, 429, 429]
    assert len(calls) == 2
    for response in results:
        if response.status_code == 429:
            assert_limited(response, "login_rate_limited", 300)
    with test_engine.connect() as connection:
        assert connection.scalars(sa.select(rate_limit_windows.c.attempts).where(
            rate_limit_windows.c.scope == scope,
        )).all() == [6]


def test_login_cleanup_is_batched_and_skips_locked_expired_rows(test_engine, independent_engine):
    columns = rate_limit_windows.c
    oldest = b"oldest"
    expired = datetime.now(UTC) - timedelta(minutes=5)
    with test_engine.begin() as connection:
        connection.execute(rate_limit_windows.insert(), [
            {"scope": "login_account", "subject": oldest, "attempts": 1, "expires_at": expired},
            *(
                {"scope": "login_account", "subject": i.to_bytes(32), "attempts": 1,
                 "expires_at": expired + timedelta(seconds=1)}
                for i in range(CLEANUP_BATCH_SIZE + 1)
            ),
        ])
    with test_engine.begin() as holder, browser(independent_engine, "192.0.2.6") as client:
        holder.execute(sa.select(columns.subject).where(columns.subject == oldest).with_for_update())
        assert login(client, "unknown", "wrong").status_code == 401
        expired_subjects = sa.select(columns.subject).where(columns.expires_at <= sa.func.clock_timestamp())
        with independent_engine.connect() as observer:
            remaining = observer.scalars(expired_subjects).all()
        assert len(remaining) == 2 and oldest in remaining
    with browser(independent_engine, "192.0.2.6") as client:
        assert login(client, "unknown", "wrong").status_code == 401
    with independent_engine.connect() as observer:
        assert observer.scalars(expired_subjects).all() == []


class FixtureProfiles:
    def fetch(self, url):
        return Page(url, b"", datetime.now(UTC))

    def parse(self, binding, page):
        return Snapshot(
            binding, page.url, page.observed_at, "admission/1",
            f"Поставщик {binding.external_key}", "Пшеничная мука", "Мука",
        )


def seed_companies(session, *keys):
    store = SourceStore(session, SPEC)
    profiles = FixtureProfiles()
    ids = []
    for key in keys:
        url = f"https://fixtures.example/{key}"
        page = profiles.fetch(url)
        snapshot = profiles.parse(Binding(SPEC.code, key, url), page)
        ids.append(store.persist(snapshot).company_id)
    return ids


def test_manual_refresh_identifies_buyer_or_guest_and_only_charges_new_jobs(test_engine, monkeypatch):
    monkeypatch.setattr(job_storage, "PUBLIC_REFRESH_PER_INITIATOR", 1)
    sessions = create_session_factory(test_engine)
    with sessions() as session:
        provision(session, ANNA_PASSWORD, BORIS_PASSWORD)
        companies = seed_companies(session, "a", "b", "c", "d", "e")
        session.commit()
    a, b, c, d, e = companies
    with (
        browser(test_engine, "192.0.2.1") as anna,
        browser(test_engine, "192.0.2.2") as anna_elsewhere,
        browser(test_engine, "192.0.2.1") as boris,
        browser(test_engine, "192.0.2.1") as guest,
        browser(test_engine, "192.0.2.1") as new_guest,
    ):
        assert login(anna, "anna", ANNA_PASSWORD).status_code == 200
        assert login(anna_elsewhere, "anna", ANNA_PASSWORD).status_code == 200
        assert login(boris, "boris", BORIS_PASSWORD).status_code == 200
        first = refresh(anna, a)
        assert first.status_code == 202
        assert anna.get(first.headers["Location"]).json()["id"] == first.json()["id"]
        limited = refresh(anna_elsewhere, b)
        assert_limited(limited, "refresh_initiator_limited", 600)
        assert "Location" not in limited.headers
        duplicate = refresh(anna_elsewhere, a)
        assert duplicate.status_code == 202 and duplicate.headers["Location"] == first.headers["Location"]
        assert refresh(boris, c).status_code == 202
        assert guest.post(f"/api/suppliers/{e}/refresh").status_code == 403
        assert refresh(guest, uuid4()).status_code == 404
        assert refresh(guest, d).status_code == 202
        assert_limited(refresh(new_guest, e), "refresh_initiator_limited", 600)
        with sessions() as session:
            assert session.scalars(sa.select(rate_limit_windows.c.attempts).where(
                rate_limit_windows.c.scope == "manual_refresh",
            )).all() == [1, 1, 1]

        expire_windows(test_engine)
        assert refresh(anna_elsewhere, b).status_code == 202
        assert refresh(guest, e).status_code == 202


def test_manual_refresh_actor_budget_is_atomic_between_apps(test_engine, independent_engine, monkeypatch):
    monkeypatch.setattr(job_storage, "PUBLIC_REFRESH_PER_INITIATOR", 1)
    sessions = create_session_factory(test_engine)
    with sessions.begin() as session:
        companies = seed_companies(session, "a", "b")
    results = simultaneous_posts([
        (engine, "192.0.2.1", f"/api/suppliers/{company_id}/refresh", None)
        for engine, company_id in zip((test_engine, independent_engine), companies, strict=True)
    ])
    accepted, refused = sorted(results, key=lambda response: response.status_code)
    assert accepted.status_code == 202
    assert_limited(refused, "refresh_initiator_limited", 600)
    with sessions() as session:
        assert session.scalars(sa.select(rate_limit_windows.c.attempts)).all() == [1]
        assert session.scalar(sa.select(sa.func.count()).select_from(RefreshJob)) == 1


def test_manual_refresh_capacity_is_atomic_and_weekly_runs_at_capacity(
    test_engine, independent_engine, monkeypatch,
):
    monkeypatch.setattr(job_storage, "PUBLIC_REFRESH_ACTIVE_CAPACITY", 2)
    sessions = create_session_factory(test_engine)
    with sessions.begin() as session:
        existing, recent, *candidates = seed_companies(session, "existing", "recent", *(str(i) for i in range(5)))
        finished = RefreshJob(
            kind="refresh", company_id=recent, manual_priority=True, state=JobState.SUCCEEDED,
            finished_at=datetime.now(UTC),
        )
        session.add(finished)
    with browser(test_engine, "192.0.2.1") as client:
        first = refresh(client, existing)
        assert first.status_code == 202
    with sessions.begin() as session:
        first_lease = job_storage.PostgresRefreshJobs(session).claim()
        assert str(first_lease.job_id) == first.json()["id"]

    cases = []
    for index, company_id in enumerate(candidates):
        engine = test_engine if index % 2 == 0 else independent_engine
        cases.append((engine, f"192.0.2.{index + 10}", f"/api/suppliers/{company_id}/refresh", None))
    responses = simultaneous_posts(cases)
    assert sorted(response.status_code for response in responses) == [202, 429, 429, 429, 429]
    rejected = [i for i, response in enumerate(responses) if response.status_code == 429]
    for i in rejected:
        assert_limited(responses[i], "refresh_queue_full", 15)
        assert responses[i].headers["Retry-After"] == "15"
        assert "Location" not in responses[i].headers
    with browser(independent_engine, "192.0.2.51") as client:
        duplicate = refresh(client, existing)
        assert duplicate.status_code == 202 and duplicate.headers["Location"] == first.headers["Location"]
        cooldown = refresh(client, recent)
        assert_limited(cooldown, "refresh_rate_limited", 60)
        assert cooldown.headers["Location"] == f"/api/refresh-jobs/{finished.id}"

    with sessions.begin() as session:
        assert session.scalars(sa.select(rate_limit_windows.c.attempts)).all() == [1, 1]
        PostgresWeeklyRuns(session).start()

    profiles = FixtureProfiles()
    worker = Worker(sessions, adapters={SPEC.adapter: profiles}, client_factory=lambda _: profiles)
    worker.claimed = 3  # Exercise the next reserved weekly turn while both public slots are occupied.
    assert worker.run_once()
    with sessions.begin() as session:
        jobs = session.scalars(sa.select(RefreshJob)).all()
        assert sum(job.manual_priority and job.state in job_storage.ACTIVE_STATES for job in jobs) == 2
        assert any(not job.manual_priority and job.state == JobState.SUCCEEDED for job in jobs)
        late_supplier, = seed_companies(session, "late")

    assert worker.apply(first_lease, worker.collect(first_lease)) == JobState.SUCCEEDED
    with browser(independent_engine, f"192.0.2.{rejected[0] + 10}") as client:
        assert refresh(client, late_supplier).status_code == 202
