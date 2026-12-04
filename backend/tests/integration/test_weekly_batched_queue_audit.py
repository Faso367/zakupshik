"""Batch sizes, historic outcomes, and concurrent PostgreSQL queue writers."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from queue import Queue
from time import monotonic, sleep
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa

from goulash.application.refresh import JobKind, JobState, SourceResult
from goulash.bootstrap import create_session_factory
from goulash.infrastructure.postgres.catalog_models import SourceBinding
from goulash.infrastructure.postgres.jobs import PostgresRefreshJobs
from goulash.infrastructure.postgres.jobs_models import RefreshAttempt, RefreshJob, WeeklyRunCompany
from goulash.infrastructure.postgres.merge import PostgresCompanyMerge
from goulash.infrastructure.postgres.weekly import PostgresWeeklyRuns
from test_refresh_jobs import SPEC, document, seed

BASE = "https://localhost"
RUN_KEY = "2026-W49"


def _advance(sessions, *, check_locks=False):
    with sessions.begin() as session:
        if check_locks:
            session.execute(sa.text("SET LOCAL lock_timeout = '3s'"))
        PostgresWeeklyRuns(session).advance()


def _measure_advance(engine, sessions):
    counts = Counter()
    attempt_rows = []

    def observe(conn, cursor, statement, params, context, executemany):
        verb = statement.lstrip().split()[0].upper()
        counts["SELECT" if verb == "WITH" else verb] += 1
        if "FROM refresh_attempts" in statement:
            attempt_rows.append(cursor.rowcount)

    sa.event.listen(engine, "after_cursor_execute", observe)
    try:
        _advance(sessions)
    finally:
        sa.event.remove(engine, "after_cursor_execute", observe)
    return counts, attempt_rows


def _finish(sessions, lease):
    with sessions.begin() as session:
        jobs = PostgresRefreshJobs(session)
        job = jobs.lock_live_lease(lease)
        assert job is not None
        assert jobs.finish(job, tuple(SourceResult(target.id, changed=True) for target in lease.bindings)) == (
            JobState.SUCCEEDED
        )


@pytest.mark.parametrize("size", [1, 10, 30])
def test_weekly_enrollment_and_completion_have_fixed_sql_budgets(test_engine, size):
    sessions = create_session_factory(test_engine)
    with sessions.begin() as session:
        companies = {
            seed(session, BASE, slug, document(slug, slug)).company_id
            for slug in (f"company-{n}" for n in range(size))
        }
    with sessions.begin() as session:
        run = PostgresWeeklyRuns(session).start(run_key=RUN_KEY)

    enrollment, attempts = _measure_advance(test_engine, sessions)
    assert enrollment == {"SELECT": 8, "INSERT": 1, "UPDATE": 2}
    assert attempts == []
    with sessions() as session:
        members = session.scalars(sa.select(WeeklyRunCompany)).all()
        assert {member.company_id for member in members} == companies
        assert len({member.job_id for member in members if member.job_id is not None}) == size

    for _ in companies:
        with sessions.begin() as session:
            lease = PostgresRefreshJobs(session).claim()
            assert lease is not None and len(lease.bindings) == 1
        _finish(sessions, lease)
    completion, attempts = _measure_advance(test_engine, sessions)
    assert completion == {"SELECT": 7, "UPDATE": 1}
    assert attempts == [size]

    with sessions.begin() as session:
        weekly = PostgresWeeklyRuns(session)
        status = weekly.get(run.id)
        assert status.state == JobState.SUCCEEDED
        assert status.summary["checked_companies"] == size
        assert status.summary["changed_company_ids"] == sorted(map(str, companies))
        assert weekly.start(run_key=RUN_KEY) == status


def test_weekly_checks_active_members_without_loading_job_rows(test_engine):
    sessions = create_session_factory(test_engine)
    with sessions.begin() as session:
        for slug in ("first", "second", "third"):
            seed(session, BASE, slug, document(slug, slug))
        PostgresWeeklyRuns(session).start(run_key=RUN_KEY)
    _advance(sessions)

    loaded_jobs = []

    def observe_load(session, model):
        if isinstance(model, RefreshJob):
            loaded_jobs.append(model.id)

    sa.event.listen(sessions, "loaded_as_persistent", observe_load)
    try:
        finished_ids = set()
        for _ in range(3):
            loaded_jobs.clear()
            counts, attempts = _measure_advance(test_engine, sessions)
            assert counts == {"SELECT": 4}
            assert attempts == []
            assert loaded_jobs == []
            with sessions.begin() as session:
                lease = PostgresRefreshJobs(session).claim()
                assert lease is not None
            _finish(sessions, lease)
            finished_ids.add(lease.job_id)

        loaded_jobs.clear()
        counts, attempts = _measure_advance(test_engine, sessions)
        assert counts == {"SELECT": 7, "UPDATE": 1}
        assert attempts == [3]
        assert set(loaded_jobs) == finished_ids and len(loaded_jobs) == 3
    finally:
        sa.event.remove(sessions, "loaded_as_persistent", observe_load)


@pytest.mark.parametrize("weekly_first", [False, True])
def test_manual_and_weekly_converge_on_one_active_job(test_engine, weekly_first):
    sessions = create_session_factory(test_engine)
    with sessions.begin() as session:
        shared = seed(session, BASE, "shared", document("shared", "Shared"))
        other = seed(session, BASE, "other", document("other", "Other"))
        run = PostgresWeeklyRuns(session).start(run_key=RUN_KEY)

    if weekly_first:
        manual_pid = Queue()

        def enqueue_manually():
            with sessions.begin() as session:
                session.execute(sa.text("SET LOCAL statement_timeout = '8s'"))
                manual_pid.put(session.scalar(sa.select(sa.func.pg_backend_pid())))
                return PostgresRefreshJobs(session).enqueue(shared.company_id).id

        with ThreadPoolExecutor(max_workers=1) as pool:
            with sessions.begin() as weekly_session:
                PostgresWeeklyRuns(weekly_session).advance()
                job_id = weekly_session.get(WeeklyRunCompany, (run.id, shared.company_id)).job_id
                manual = pool.submit(enqueue_manually)
                pid = manual_pid.get(timeout=5)
                weekly_pid = weekly_session.scalar(sa.select(sa.func.pg_backend_pid()))
                deadline = monotonic() + 5
                with test_engine.connect() as observer:
                    while weekly_pid not in observer.scalar(sa.select(sa.func.pg_blocking_pids(pid))):
                        if monotonic() >= deadline:
                            pytest.fail("Manual enqueue did not wait for the weekly company row lock")
                        sleep(0.01)
            assert manual.result(timeout=5) == job_id
    else:
        with sessions.begin() as manual_session:
            job_id = PostgresRefreshJobs(manual_session).enqueue(shared.company_id).id
            _advance(sessions, check_locks=True)
            with sessions() as session:
                locked = session.get(WeeklyRunCompany, (run.id, shared.company_id))
                assert locked.job_id is None and not locked.skipped
                assert session.get(WeeklyRunCompany, (run.id, other.company_id)).job_id is not None
        _advance(sessions)

    with sessions() as session:
        assert session.get(WeeklyRunCompany, (run.id, shared.company_id)).job_id == job_id
        assert session.scalars(sa.select(RefreshJob.id).where(RefreshJob.company_id == shared.company_id)).all() == [
            job_id
        ]
        assert session.get(RefreshJob, job_id).manual_priority is not weekly_first


def test_weekly_retries_a_job_row_held_by_a_finishing_worker(test_engine):
    sessions = create_session_factory(test_engine)
    with sessions.begin() as session:
        company = seed(session, BASE, "held", document("held", "Held"))
        run = PostgresWeeklyRuns(session).start(run_key=RUN_KEY)
        assert PostgresRefreshJobs(session).enqueue(company.company_id).state == JobState.QUEUED
    with sessions.begin() as session:
        lease = PostgresRefreshJobs(session).claim()

    with sessions.begin() as worker:
        queue = PostgresRefreshJobs(worker)
        job = queue.lock_live_lease(lease)
        assert job is not None
        _advance(sessions, check_locks=True)
        with sessions() as session:
            member = session.get(WeeklyRunCompany, (run.id, company.company_id))
            assert member.job_id is None and not member.skipped
            assert PostgresWeeklyRuns(session).get(run.id).state == JobState.RUNNING
        # A finishing worker can still lock the company and publish.
        assert queue.lock_company(company.company_id) is not None
        assert queue.finish(job, (SourceResult(company.binding_id),)) == JobState.SUCCEEDED

    _advance(sessions)
    with sessions() as session:
        assert session.get(WeeklyRunCompany, (run.id, company.company_id)).job_id == lease.job_id
        assert PostgresWeeklyRuns(session).get(run.id).summary["checked_companies"] == 1


@pytest.mark.parametrize("commit_before_lock", [False, True])
def test_weekly_resolves_concurrent_merge_chain_to_one_job(test_engine, commit_before_lock):
    sessions = create_session_factory(test_engine)
    with sessions.begin() as session:
        a = seed(session, BASE, "a", document("a", "Company A"))
        b = seed(session, BASE, "b", document("b", "Company B"))
        run = PostgresWeeklyRuns(session).start(run_key=RUN_KEY)
    with sessions.begin() as session:
        c = seed(session, BASE, "c", document("c", "Company C"))

    with sessions.begin() as merge_session:
        merge = PostgresCompanyMerge(merge_session)
        merge.merge(b.company_id, a.company_id)
        merge.merge(c.company_id, b.company_id)
        if commit_before_lock:
            committed = False

            def commit_merge(conn, cursor, statement, params, context, executemany):
                nonlocal committed
                if "FROM companies" in statement and "FOR UPDATE SKIP LOCKED" in statement:
                    merge_session.commit()
                    committed = True

            sa.event.listen(test_engine, "before_cursor_execute", commit_merge)
            try:
                _advance(sessions, check_locks=True)
            finally:
                sa.event.remove(test_engine, "before_cursor_execute", commit_merge)
            assert committed
        else:
            _advance(sessions, check_locks=True)
        with sessions() as session:
            members = session.scalars(sa.select(WeeklyRunCompany)).all()
            assert {member.company_id for member in members} == {a.company_id, b.company_id}
            assert all(member.job_id is None and not member.skipped for member in members)
            assert session.scalar(sa.select(sa.func.count()).select_from(RefreshJob)) == 0

    _advance(sessions)
    with sessions.begin() as session:
        lease = PostgresRefreshJobs(session).claim()
        assert {binding.id for binding in lease.bindings} == {a.binding_id, b.binding_id, c.binding_id}
        assert {binding.company_id for binding in lease.bindings} == {c.company_id}
        assert set(session.scalars(sa.select(WeeklyRunCompany.job_id))) == {lease.job_id}
        assert session.scalar(sa.select(sa.func.count()).select_from(RefreshJob)) == 1
    _finish(sessions, lease)
    _advance(sessions)
    with sessions.begin() as session:
        status = PostgresWeeklyRuns(session).start(run_key=RUN_KEY)
        assert status.state == JobState.SUCCEEDED
        assert status.summary["checked_companies"] == 1
        assert status.summary["changed_company_ids"] == [str(c.company_id)]


def test_weekly_waits_for_active_job_that_does_not_cover_a_new_binding(test_engine):
    sessions = create_session_factory(test_engine)
    with sessions.begin() as session:
        company = seed(session, BASE, "scope", document("scope", "Scope"))
        run = PostgresWeeklyRuns(session).start(run_key=RUN_KEY)
        manual_id = PostgresRefreshJobs(session).enqueue(company.company_id).id
    with sessions.begin() as session:
        lease = PostgresRefreshJobs(session).claim()
        assert lease.job_id == manual_id
        assert {binding.id for binding in lease.bindings} == {company.binding_id}
    with sessions.begin() as session:
        source_id = session.get(SourceBinding, company.binding_id).source_id
        new_binding = SourceBinding(
            source_id=source_id, company_id=company.company_id, current_url=f"{BASE}/new-binding",
        )
        session.add(new_binding)
        session.flush()
        covered = {company.binding_id, new_binding.id}
        history = RefreshJob(
            kind=JobKind.REFRESH, company_id=company.company_id, state=JobState.SUCCEEDED,
            finished_at=run.created_at, binding_ids=list(covered),
        )
        session.add(history)

    _advance(sessions)
    with sessions() as session:
        member = session.get(WeeklyRunCompany, (run.id, company.company_id))
        assert member.job_id is None and not member.skipped
        assert session.scalar(sa.select(sa.func.count()).select_from(RefreshJob)) == 2
    _finish(sessions, lease)
    _advance(sessions)
    with sessions() as session:
        member = session.get(WeeklyRunCompany, (run.id, company.company_id))
        assert member.job_id == history.id
        status = PostgresWeeklyRuns(session).get(run.id)
        assert status.state == JobState.SUCCEEDED and status.summary["checked_companies"] == 1


def test_weekly_reuses_only_recent_covering_history_and_combines_attempts(test_engine):
    sessions = create_session_factory(test_engine)
    with sessions.begin() as session:
        selected = seed(session, BASE, "selected", document("selected", "Selected"))
        disabled = seed(
            session, BASE, "disabled", document("disabled", "Disabled"),
            spec=replace(SPEC, code="disabled", crawl_mode="disabled"),
        )
        stale = seed(session, BASE, "stale", document("stale", "Stale"))
        source_id = session.get(SourceBinding, selected.binding_id).source_id
        direct = SourceBinding(source_id=source_id, company_id=selected.company_id, current_url=f"{BASE}/direct")
        session.add(direct)
        session.flush()
        binding_ids = [selected.binding_id, direct.id]
        run = PostgresWeeklyRuns(session).start(run_key=RUN_KEY)
        latest_id = UUID(int=1)
        stale_id = UUID(int=4)
        historic_jobs = [
            {
                "id": uuid4(), "kind": JobKind.REFRESH, "state": JobState.SUCCEEDED,
                "company_id": selected.company_id, "binding_ids": binding_ids,
                "finished_at": run.created_at - timedelta(days=1, seconds=number),
            }
            for number in range(250)
        ]
        historic_jobs.extend(
            {
                "id": job_id, "kind": JobKind.REFRESH, "state": JobState.PARTIAL,
                "company_id": selected.company_id, "binding_ids": scope,
                "finished_at": run.created_at + timedelta(seconds=seconds),
                "error": error,
            }
            for job_id, scope, seconds, error in (
                (latest_id, binding_ids, 0, "source_failed"),
                (UUID(int=2), binding_ids, 0, None),
                (UUID(int=3), [selected.binding_id], 1, None),
            )
        )
        session.execute(sa.insert(RefreshJob), historic_jobs)
        session.add(RefreshJob(
            id=stale_id, kind=JobKind.REFRESH, state=JobState.SUCCEEDED,
            company_id=stale.company_id, binding_ids=[stale.binding_id],
            finished_at=run.created_at - timedelta(microseconds=1),
        ))

        def outcome(binding_id, *, changed=False, error=None):
            return {
                "target_id": str(binding_id), "changed": changed, "error": error,
                "new_company_ids": [], "merged_company_ids": [], "review_count": 0,
            }

        # Legacy JSON without the later optional fields also appears in stored attempts.
        historical_attempts = [
            {
                "job_id": row["id"], "number": 1, "state": "succeeded",
                "started_at": run.created_at, "finished_at": run.created_at,
                "results": [outcome(selected.binding_id, changed=True)],
            }
            for row in historic_jobs if row["id"] != latest_id
        ]
        session.execute(sa.insert(RefreshAttempt), historical_attempts + [
            {
                "job_id": latest_id, "number": number, "state": state,
                "started_at": run.created_at, "finished_at": run.created_at, "results": results,
            }
            for number, state, results in (
                (1, "retry", [outcome(selected.binding_id, changed=True), outcome(direct.id, error="throttled")]),
                (2, "expired", [outcome(direct.id, changed=True)]),
                (3, "partial", [outcome(selected.binding_id, error="unavailable"), outcome(direct.id, error="bad")]),
            )
        ])

    counts, attempts = _measure_advance(test_engine, sessions)
    assert counts["SELECT"] == 9
    assert counts["INSERT"] == 1
    assert attempts == []
    with sessions.begin() as session:
        lease = PostgresRefreshJobs(session).claim()
        assert lease is not None and lease.job_id != stale_id
        assert session.get(WeeklyRunCompany, (run.id, stale.company_id)).job_id == lease.job_id
        assert {binding.id for binding in lease.bindings} == {stale.binding_id}
    _finish(sessions, lease)
    completion, attempts = _measure_advance(test_engine, sessions)
    assert completion == {"SELECT": 7, "UPDATE": 1}
    assert attempts == [3]
    with sessions() as session:
        status = PostgresWeeklyRuns(session).get(run.id)
        assert session.get(WeeklyRunCompany, (run.id, selected.company_id)).job_id == latest_id
        assert session.get(WeeklyRunCompany, (run.id, disabled.company_id)).skipped
        assert status.state == JobState.PARTIAL
        assert status.summary["checked_companies"] == 2
        assert status.summary["changed_company_ids"] == sorted(map(str, (selected.company_id, stale.company_id)))
        assert [error["code"] for error in status.summary["source_errors"]] == ["bad", "source_failed"]
