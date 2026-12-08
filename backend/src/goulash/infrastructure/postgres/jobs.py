"""Transactional queue operations. The caller ends every transaction."""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from math import ceil
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session, selectinload

from goulash.application.catalog import DisputedFact, Evidence, FactClaim
from goulash.application.refresh import (
    BindingTarget,
    CompanyNotFound,
    ConfirmedFact,
    FactOutcome,
    JobKind,
    JobState,
    JobStatus,
    Lease,
    NothingToRefresh,
    RefreshInitiatorLimited,
    RefreshQueueFull,
    RefreshRateLimited,
    SourceResult,
    SourceTarget,
)
from goulash.infrastructure.postgres.catalog_models import Company, Offer, Source, SourceBinding, SupplierProduct
from goulash.infrastructure.postgres.jobs_models import RefreshAttempt, RefreshJob, WeeklyDiscoverySource
from goulash.infrastructure.postgres.rate_limits import RateLimitWindows

ACTIVE_STATES = (JobState.QUEUED, JobState.RUNNING)
MAX_ATTEMPTS = 3
LEASE_DURATION = timedelta(minutes=2)
PUBLIC_REFRESH_COOLDOWN = timedelta(minutes=1)
PUBLIC_REFRESH_WINDOW = timedelta(minutes=10)
PUBLIC_REFRESH_PER_INITIATOR = 4
PUBLIC_REFRESH_ACTIVE_CAPACITY = 16
PUBLIC_REFRESH_QUEUE_RETRY_SECONDS = 15


def _source_target(source: Source, discovery_url: str | None = None) -> SourceTarget:
    return SourceTarget(
        source.id, source.code, source.adapter, source.kind, tuple(source.allowed_hosts), source.crawl_mode,
        discovery_url,
    )


def _result_json(result: SourceResult) -> dict:
    return {
        "target_id": str(result.target_id),
        **({"discovery_key": result.discovery_key} if result.discovery_key is not None else {}),
        "error": result.error,
        "changed": result.changed,
        "new_company_ids": [str(company_id) for company_id in result.new_company_ids],
        "merged_company_ids": [str(company_id) for company_id in result.merged_company_ids],
        "review_count": result.review_count,
        "url": result.url,
        "last_success_at": result.last_success_at.isoformat() if result.last_success_at is not None else None,
        "http_status": result.http_status,
        "retry_after": result.retry_after.total_seconds() if result.retry_after is not None else None,
        "facts": [
            {
                "offer_id": str(fact.offer_id),
                "kind": fact.kind,
                "url": fact.url,
                "status": fact.status,
                "current": _confirmed_json(fact.current),
                "previous": _confirmed_json(fact.previous),
                "disputed": _disputed_json(fact.disputed),
            }
            for fact in result.facts
        ],
    }


def _confirmed_json(value: ConfirmedFact | None) -> dict | None:
    if value is None:
        return None
    return {
        "value": value.value, "last_confirmed_at": value.last_confirmed_at.isoformat(),
        "evidence": _evidence_json(value.evidence),
    }


def _evidence_json(evidence: Evidence | None) -> dict | None:
    if evidence is None:
        return None
    return {"url": evidence.url, "quote": evidence.quote, "observed_at": evidence.observed_at.isoformat()}


def _evidence(data: dict | None) -> Evidence | None:
    if data is None:
        return None
    return Evidence(data["url"], data["quote"], datetime.fromisoformat(data["observed_at"]))


def _disputed_json(dispute: DisputedFact | None) -> dict | None:
    if dispute is None:
        return None
    return {
        "kind": dispute.kind, "scope_key": dispute.scope_key,
        "delivery_rule_id": str(dispute.delivery_rule_id) if dispute.delivery_rule_id else None,
        "claims": [{"value": claim.value, "evidence": _evidence_json(claim.evidence)} for claim in dispute.claims],
    }


def _disputed(data: dict | None) -> DisputedFact | None:
    if data is None:
        return None
    rule_id = data["delivery_rule_id"]
    return DisputedFact(
        data["kind"], data["scope_key"], UUID(rule_id) if rule_id is not None else None,
        tuple(FactClaim(claim["value"], _evidence(claim["evidence"])) for claim in data["claims"]),
    )


def _confirmed(data: dict | None) -> ConfirmedFact | None:
    if data is None:
        return None
    return ConfirmedFact(data["value"], datetime.fromisoformat(data["last_confirmed_at"]), _evidence(data.get("evidence")))


def _source_result(data: dict) -> SourceResult:
    checked_at = data.get("last_success_at")
    retry_after = data.get("retry_after")
    return SourceResult(
        UUID(data["target_id"]), data["error"], data["changed"],
        tuple(map(UUID, data["new_company_ids"])), tuple(map(UUID, data["merged_company_ids"])), data["review_count"],
        data.get("url"), datetime.fromisoformat(checked_at) if checked_at is not None else None,
        data.get("http_status"),
        tuple(
            FactOutcome(
                UUID(fact["offer_id"]), fact["kind"], fact["url"], fact["status"],
                _confirmed(fact.get("current")), _confirmed(fact.get("previous")), _disputed(fact.get("disputed")),
            )
            for fact in data.get("facts", ())
        ),
        timedelta(seconds=retry_after) if retry_after is not None else None,
        discovery_key=data.get("discovery_key"),
    )


class PostgresRefreshJobs:
    def __init__(
        self, session: Session, *, lease_duration: timedelta = LEASE_DURATION, max_attempts: int = MAX_ATTEMPTS,
    ):
        self.session = session
        self.lease_duration = lease_duration
        self.max_attempts = max_attempts

    def now(self) -> datetime:
        return self.session.scalar(sa.select(sa.func.clock_timestamp()))

    def lock_company(self, company_id: UUID) -> Company | None:
        visited = set()
        while company_id not in visited:
            visited.add(company_id)
            company = self.session.get(Company, company_id, with_for_update=True, populate_existing=True)
            if company is None or company.merged_into_id is None:
                return company
            company_id = company.merged_into_id
        raise RuntimeError("Circular company redirect")

    def active_for_company(self, company_id: UUID) -> RefreshJob | None:
        return self.session.scalar(sa.select(RefreshJob).where(
            RefreshJob.company_id == company_id, RefreshJob.state.in_(ACTIVE_STATES),
        ))

    def new_company_job(self, company_id: UUID, *, manual_priority: bool = False) -> RefreshJob:
        job = RefreshJob(kind=JobKind.REFRESH, company_id=company_id, manual_priority=manual_priority)
        self.session.add(job)
        self.session.flush()
        return job

    def enqueue(self, company_id: UUID, *, initiator: str = "internal") -> JobStatus:
        company = self.lock_company(company_id)
        if company is None or company.publication_status != "published":
            raise CompanyNotFound(company_id)
        job = self.active_for_company(company.id)
        if job is not None:
            return self.status(job)
        if not self.bindings(company.id):
            raise NothingToRefresh(company_id)
        recent = self.session.scalar(
            sa.select(RefreshJob)
            .where(RefreshJob.company_id == company.id, RefreshJob.finished_at.is_not(None))
            .order_by(RefreshJob.finished_at.desc(), RefreshJob.id).limit(1),
        )
        if recent is not None:
            remaining = recent.finished_at + PUBLIC_REFRESH_COOLDOWN - self.now()
            if remaining > timedelta():
                raise RefreshRateLimited(recent.id, ceil(remaining.total_seconds()))
        windows = RateLimitWindows(self.session, serialize_manual_admission=True)
        if retry_after := windows.retry_after("manual_refresh", initiator, PUBLIC_REFRESH_PER_INITIATOR):
            raise RefreshInitiatorLimited(retry_after)
        active_manual = self.session.scalar(
            sa.select(sa.func.count()).select_from(RefreshJob).where(
                RefreshJob.manual_priority.is_(True), RefreshJob.state.in_(ACTIVE_STATES),
            ),
        )
        if active_manual >= PUBLIC_REFRESH_ACTIVE_CAPACITY:
            raise RefreshQueueFull(PUBLIC_REFRESH_QUEUE_RETRY_SECONDS)
        windows.record("manual_refresh", initiator, PUBLIC_REFRESH_WINDOW, PUBLIC_REFRESH_PER_INITIATOR)
        windows.prune_expired()
        return self.status(self.new_company_job(company.id, manual_priority=True))

    @staticmethod
    def _combine(
        previous: tuple[SourceResult, ...], current: tuple[SourceResult, ...],
    ) -> tuple[SourceResult, ...]:
        by_target = {row.target_id: row for row in previous}
        for result in current:
            older = by_target.get(result.target_id)
            if older is None or older.error is not None or result.error is None:
                by_target[result.target_id] = result
        return tuple(by_target.values())

    @staticmethod
    def _finished_attempts(*columns):
        return sa.select(*columns).where(
            RefreshAttempt.finished_at.is_not(None), RefreshAttempt.state != "expired",
        )

    def _results(self, job: RefreshJob) -> tuple[SourceResult, ...]:
        attempts = self.session.scalars(
            self._finished_attempts(RefreshAttempt.results).where(RefreshAttempt.job_id == job.id)
            .order_by(RefreshAttempt.number),
        ).all()
        return self._combine_attempts(job, attempts)

    @staticmethod
    def _combine_discovery(
        previous: tuple[SourceResult, ...], current: tuple[SourceResult, ...],
    ) -> tuple[SourceResult, ...]:
        # Each retry walks the current listing again. Keep committed discoveries
        # and review counts, but report errors from the latest walk only.
        if not previous:
            return current
        profiles = {row.discovery_key or row.url: row for row in previous if row.error is None}
        errors = []
        for row in current:
            if row.error:
                errors.append(row)
                continue
            key = row.discovery_key or row.url
            older = profiles.get(key)
            if older is not None:
                row = replace(
                    row, changed=older.changed or row.changed,
                    new_company_ids=tuple(dict.fromkeys(older.new_company_ids + row.new_company_ids)),
                    merged_company_ids=tuple(dict.fromkeys(older.merged_company_ids + row.merged_company_ids)),
                    review_count=max(older.review_count, row.review_count),
                    last_success_at=row.last_success_at or older.last_success_at,
                )
            profiles[key] = row
        return (*profiles.values(), *errors)

    def _combine_attempts(self, job: RefreshJob, attempts: Sequence[list[dict]]) -> tuple[SourceResult, ...]:
        combine = self._combine_discovery if job.kind == JobKind.DISCOVERY else self._combine
        combined = ()
        for attempt in attempts:
            combined = combine(combined, tuple(_source_result(row) for row in attempt))
        return combined

    def status(self, job: RefreshJob) -> JobStatus:
        return self._status(job, self._results(job))

    def statuses(self, jobs: Sequence[RefreshJob]) -> list[JobStatus]:
        if not jobs:
            return []
        job_ids = sa.any_(sa.literal([job.id for job in jobs], type_=ARRAY(sa.Uuid)))
        attempts = defaultdict(list)
        for job_id, results in self.session.execute(
            self._finished_attempts(RefreshAttempt.job_id, RefreshAttempt.results)
            .where(RefreshAttempt.job_id == job_ids)
            .order_by(RefreshAttempt.job_id, RefreshAttempt.number),
        ):
            attempts[job_id].append(results)
        return [self._status(job, self._combine_attempts(job, attempts[job.id])) for job in jobs]

    @staticmethod
    def _status(job: RefreshJob, results: tuple[SourceResult, ...]) -> JobStatus:
        return JobStatus(
            job.id, JobKind(job.kind), JobState(job.state), job.company_id, job.created_at, job.started_at,
            job.finished_at, job.attempt_count, results, job.error,
        )

    def get(self, job_id: UUID) -> JobStatus | None:
        job = self.session.get(RefreshJob, job_id)
        return self.status(job) if job is not None and job.kind == JobKind.REFRESH else None

    def latest(self, company_id: UUID) -> JobStatus | None:
        job = self.session.scalar(
            sa.select(RefreshJob).where(RefreshJob.company_id == company_id)
            .order_by(RefreshJob.created_at.desc(), RefreshJob.id).limit(1),
        )
        return self.status(job) if job is not None else None

    def bindings(self, company_id: UUID, binding_ids: Iterable[UUID] | None = None) -> tuple[BindingTarget, ...]:
        own_offer_ids = sa.select(Offer.id).join(Offer.supplier_product).where(
            SupplierProduct.company_id == company_id,
        )
        statement = (
            sa.select(SourceBinding, Source)
            .join(Source, Source.id == SourceBinding.source_id)
            .options(selectinload(SourceBinding.keys))
            .where(
                sa.or_(SourceBinding.company_id == company_id, SourceBinding.offer_id.in_(own_offer_ids)),
                Source.crawl_mode != "disabled",
            )
            .order_by(SourceBinding.id)
        )
        if binding_ids is not None:
            statement = statement.where(SourceBinding.id.in_(tuple(binding_ids)))
        return tuple(
            BindingTarget(
                binding.id, _source_target(source), company_id, binding.offer_id, binding.current_url,
                tuple(key.external_key for key in binding.keys),
            )
            for binding, source in self.session.execute(statement)
        )

    def _next(self, *, prefer_weekly: bool) -> RefreshJob | None:
        current_time = sa.func.clock_timestamp()
        priority = RefreshJob.manual_priority.asc() if prefer_weekly else RefreshJob.manual_priority.desc()
        return self.session.scalar(
            sa.select(RefreshJob)
            .where(sa.or_(
                sa.and_(RefreshJob.state == JobState.QUEUED, RefreshJob.available_at <= current_time),
                sa.and_(RefreshJob.state == JobState.RUNNING, RefreshJob.lease_expires_at <= current_time),
            ))
            .order_by(priority, RefreshJob.available_at, RefreshJob.created_at, RefreshJob.id)
            .limit(1)
            .with_for_update(skip_locked=True),
        )

    def _expire(self, job: RefreshJob, now: datetime) -> None:
        attempt = self.session.get_one(RefreshAttempt, job.active_token)
        attempt.state = "expired"
        attempt.finished_at = now
        job.active_token = job.lease_expires_at = None
        job.error = "lease_expired"
        job.state = JobState.QUEUED
        if job.attempt_count >= self.max_attempts:
            had_success = any(result.error is None for result in self._results(job))
            job.state = JobState.PARTIAL if had_success else JobState.FAILED
            job.finished_at = now
        self.session.flush()

    def claim(self, *, prefer_weekly: bool = False) -> Lease | None:
        while (job := self._next(prefer_weekly=prefer_weekly)) is not None:
            now = self.now()
            if job.state == JobState.RUNNING:
                self._expire(job, now)
                if job.state not in ACTIVE_STATES:
                    continue

            bindings = ()
            discovery_source = None
            if job.kind == JobKind.REFRESH:
                previous = self._results(job)
                retry_ids = tuple(
                    result.target_id for result in previous if result.error and result.retry_after is not None
                )
                bindings = self.bindings(job.company_id, retry_ids if previous else job.binding_ids)
                if job.binding_ids is None:
                    job.binding_ids = [binding.id for binding in bindings]
            else:
                source = self.session.get_one(Source, job.source_id)
                discovery = self.session.get(WeeklyDiscoverySource, source.id)
                if discovery is not None and source.crawl_mode != "disabled":
                    discovery_source = _source_target(source, discovery.url)

            token = uuid4()
            job.started_at = job.started_at or now
            job.state = JobState.RUNNING
            job.active_token = token
            job.lease_expires_at = now + self.lease_duration
            job.attempt_count += 1
            job.error = None
            self.session.add(RefreshAttempt(
                token=token, job_id=job.id, number=job.attempt_count, state="running", started_at=now,
            ))
            return Lease(job.id, token, bindings, discovery_source)
        return None

    def lock_live_lease(self, lease: Lease) -> RefreshJob | None:
        return self.session.scalar(
            sa.select(RefreshJob)
            .where(
                RefreshJob.id == lease.job_id,
                RefreshJob.active_token == lease.token,
                RefreshJob.lease_expires_at > sa.func.clock_timestamp(),
            )
            .with_for_update(),
        )

    def renew(self, lease: Lease) -> bool:
        job = self.lock_live_lease(lease)
        if job is None:
            return False
        job.lease_expires_at = self.now() + self.lease_duration
        return True

    def lock_binding(self, target: BindingTarget) -> SourceBinding | None:
        binding = self.session.get(SourceBinding, target.id, with_for_update=True, populate_existing=True)
        if binding is None or binding.current_url != target.url or binding.offer_id != target.offer_id:
            return None
        if binding.offer_id is not None:
            offer = self.session.get_one(Offer, binding.offer_id)
            company_id = self.session.get_one(SupplierProduct, offer.supplier_product_id).company_id
        else:
            company_id = binding.company_id
        return binding if company_id == target.company_id else None

    def finish(
        self,
        job: RefreshJob,
        results: tuple[SourceResult, ...],
        *,
        retry_delay: timedelta | None = None,
        error: str | None = None,
    ) -> JobState:
        now = self.now()
        combine = self._combine_discovery if job.kind == JobKind.DISCOVERY else self._combine
        combined = combine(self._results(job), results)
        success_count = sum(result.error is None for result in combined)
        state = JobState.FAILED
        if combined and success_count == len(combined):
            state = JobState.SUCCEEDED
        elif success_count:
            state = JobState.PARTIAL
        attempt = self.session.get_one(RefreshAttempt, job.active_token)
        attempt.finished_at = now
        attempt.results = [_result_json(result) for result in results]
        job.active_token = job.lease_expires_at = None
        retryable = (
            any(result.retry_after is not None for result in results)
            if job.kind == JobKind.REFRESH else (success_count == 0 or any(row.http_status == 429 for row in results))
        )
        if retryable and retry_delay is not None and job.attempt_count < self.max_attempts:
            attempt.state = "retry"
            job.state = JobState.QUEUED
            job.error = error or "retry_scheduled"
            job.available_at = now + retry_delay
        else:
            attempt.state = state
            job.state = state
            job.error = error
            job.finished_at = now
        return JobState(job.state)
