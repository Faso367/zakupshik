"""Enroll known suppliers and approved discovery sources in an idempotent weekly run."""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, insert
from sqlalchemy.orm import Session

from goulash.application.import_catalog import SourceSpec
from goulash.application.refresh import JobKind, JobState
from goulash.application.weekly import WeeklyStatus, week_key
from goulash.infrastructure.postgres.catalog_models import Company, Offer, Source, SourceBinding, SupplierProduct
from goulash.infrastructure.postgres.jobs import ACTIVE_STATES, PostgresRefreshJobs
from goulash.infrastructure.postgres.jobs_models import (
    RefreshJob,
    WeeklyDiscoverySource,
    WeeklyRun,
    WeeklyRunCompany,
)


def _status(run: WeeklyRun) -> WeeklyStatus:
    return WeeklyStatus(
        run.id, run.run_key, JobState(run.state), run.created_at, run.started_at,
        run.finished_at, run.summary,
    )


def configure_discovery(session: Session, spec: SourceSpec, seed: str) -> None:
    session.execute(
        insert(Source)
        .values(
            code=spec.code, adapter=spec.adapter, kind=spec.kind,
            allowed_hosts=list(spec.allowed_hosts), crawl_mode=spec.crawl_mode,
        )
        .on_conflict_do_nothing(index_elements=[Source.code]),
    )
    source = session.scalars(sa.select(Source).where(Source.code == spec.code)).one()
    if source.adapter != spec.adapter or set(source.allowed_hosts) != set(spec.allowed_hosts):
        raise ValueError(f"Existing registration for {spec.code} has different transport settings")
    session.execute(
        insert(WeeklyDiscoverySource)
        .values(source_id=source.id, url=seed)
        .on_conflict_do_update(index_elements=[WeeklyDiscoverySource.source_id], set_={"url": seed}),
    )


class PostgresWeeklyRuns:
    def __init__(self, session: Session):
        self.session = session
        self.jobs = PostgresRefreshJobs(session)

    def start(self, *, run_key: str | None = None) -> WeeklyStatus:
        # Keep enrollment atomic even when a timer and manual launch coincide.
        self.session.execute(sa.select(sa.func.pg_advisory_xact_lock(sa.func.hashtext("goulash:weekly"))))
        key = run_key or week_key(self.jobs.now())
        existing = self.session.scalar(sa.select(WeeklyRun).where(WeeklyRun.run_key == key))
        if existing is not None:
            return _status(existing)
        run = WeeklyRun(run_key=key)
        self.session.add(run)
        self.session.flush()
        company_ids = self.session.scalars(
            sa.select(Company.id).where(Company.publication_status == "published").order_by(Company.id),
        ).all()
        self.session.add_all(
            WeeklyRunCompany(weekly_run_id=run.id, company_id=company_id) for company_id in company_ids
        )
        source_ids = self.session.scalars(
            sa.select(WeeklyDiscoverySource.source_id)
            .join(Source, Source.id == WeeklyDiscoverySource.source_id)
            .where(Source.crawl_mode == "discovery")
            .order_by(WeeklyDiscoverySource.source_id),
        )
        self.session.add_all(
            RefreshJob(kind=JobKind.DISCOVERY, weekly_run_id=run.id, source_id=source_id)
            for source_id in source_ids
        )
        return _status(run)

    def advance(self) -> None:
        run = self.session.scalar(
            sa.select(WeeklyRun).where(WeeklyRun.state.in_(ACTIVE_STATES))
            .order_by(WeeklyRun.created_at).limit(1).with_for_update(skip_locked=True),
        )
        if run is None:
            return
        run.state = JobState.RUNNING
        run.started_at = run.started_at or self.jobs.now()
        if self.session.scalar(sa.select(sa.exists().where(
            RefreshJob.weekly_run_id == run.id, RefreshJob.state.in_(ACTIVE_STATES),
        ))):
            return
        pending = self.session.scalars(
            sa.select(WeeklyRunCompany)
            .where(
                WeeklyRunCompany.weekly_run_id == run.id,
                WeeklyRunCompany.job_id.is_(None), WeeklyRunCompany.skipped.is_(False),
            )
            .order_by(WeeklyRunCompany.company_id),
        ).all()
        if pending:
            self._enroll_pending(pending, run.created_at)
            self.session.flush()
        if any(member.job_id is None and not member.skipped for member in pending):
            return
        # The worker advances between jobs. Only load their records for the final summary.
        active_members = (
            sa.select(1).select_from(WeeklyRunCompany)
            .join(RefreshJob, RefreshJob.id == WeeklyRunCompany.job_id)
            .where(WeeklyRunCompany.weekly_run_id == run.id, RefreshJob.state.in_(ACTIVE_STATES))
        )
        if self.session.scalar(sa.select(active_members.exists())):
            return

        job_ids = sa.select(WeeklyRunCompany.job_id.label("id")).where(
            WeeklyRunCompany.weekly_run_id == run.id, WeeklyRunCompany.job_id.is_not(None),
        ).union(sa.select(RefreshJob.id).where(RefreshJob.weekly_run_id == run.id)).subquery()
        jobs = self.session.scalars(
            sa.select(RefreshJob).join(job_ids, job_ids.c.id == RefreshJob.id).order_by(RefreshJob.id),
        ).all()
        self._complete(run, jobs)

    def _canonical_companies(self, members: list[WeeklyRunCompany]) -> dict[UUID, UUID]:
        redirects = sa.select(Company.id.label("member_id"), Company.id, Company.merged_into_id).where(
            Company.id == sa.any_(sa.literal([member.company_id for member in members], type_=ARRAY(sa.Uuid))),
        ).cte(recursive=True)
        # UNION also terminates if stored redirects contain a cycle.
        redirects = redirects.union(
            sa.select(redirects.c.member_id, Company.id, Company.merged_into_id)
            .join(redirects, Company.id == redirects.c.merged_into_id),
        )
        canonical = dict(self.session.execute(
            sa.select(redirects.c.member_id, redirects.c.id).where(redirects.c.merged_into_id.is_(None)),
        ).tuples().all())
        if len(canonical) != len(members):
            raise RuntimeError("Circular company redirect")
        return canonical

    def _enroll_pending(self, members: list[WeeklyRunCompany], created_at: datetime) -> None:
        canonical = self._canonical_companies(members)
        # Use the same row locks and UUID order as merge. Leave busy rows or new
        # redirects pending so the next advance resolves them in a fresh snapshot.
        locked = dict(self.session.execute(
            sa.select(Company.id, Company.publication_status)
            .where(
                Company.id == sa.any_(sa.literal(sorted(set(canonical.values())), type_=ARRAY(sa.Uuid))),
                Company.merged_into_id.is_(None),
            )
            .order_by(Company.id).with_for_update(skip_locked=True),
        ).tuples().all())
        published = [company_id for company_id, state in locked.items() if state == "published"]
        candidates = self._enrollment_candidates(published, created_at) if published else []
        reusable_ids = [job_id for _, _, job_id in candidates if job_id is not None]
        # Linking a job takes a foreign-key lock. Skip a lease holder that may
        # itself need a company lock to publish its results.
        reusable = {}
        if reusable_ids:
            reusable = dict(self.session.execute(
                sa.select(RefreshJob.id, RefreshJob.binding_ids)
                .where(RefreshJob.id == sa.any_(sa.literal(reusable_ids, type_=ARRAY(sa.Uuid))))
                .order_by(RefreshJob.id).with_for_update(read=True, key_share=True, skip_locked=True),
            ).tuples().all())
        new_jobs = {
            company_id: RefreshJob(kind=JobKind.REFRESH, company_id=company_id)
            for company_id, _, job_id in candidates if job_id is None
        }
        self.session.add_all(new_jobs.values())
        self.session.flush()
        jobs = {company_id: job.id for company_id, job in new_jobs.items()}
        for company_id, binding_ids, job_id in candidates:
            if job_id is not None and job_id in reusable:
                scope = reusable[job_id]
                if scope is None or set(binding_ids).issubset(scope):
                    jobs[company_id] = job_id
        with_bindings = {company_id for company_id, _, _ in candidates}
        for member in members:
            company_id = canonical[member.company_id]
            if company_id in locked:
                member.skipped = company_id not in with_bindings
                member.job_id = jobs.get(company_id)

    def _enrollment_candidates(
        self, published: list[UUID], created_at: datetime,
    ) -> Sequence[tuple[UUID, list[UUID], UUID | None]]:
        company_ids = sa.any_(sa.literal(published, type_=ARRAY(sa.Uuid)))
        bindings = sa.select(
            SourceBinding.company_id, SourceBinding.id.label("binding_id"), SourceBinding.source_id,
        ).where(SourceBinding.company_id == company_ids).union_all(
            sa.select(SupplierProduct.company_id, SourceBinding.id, SourceBinding.source_id)
            .join(Offer, Offer.supplier_product_id == SupplierProduct.id)
            .join(SourceBinding, SourceBinding.offer_id == Offer.id)
            .where(SupplierProduct.company_id == company_ids),
        ).subquery()
        scope = (
            sa.select(bindings.c.company_id, sa.func.array_agg(bindings.c.binding_id).label("binding_ids"))
            .join(Source, Source.id == bindings.c.source_id)
            .where(Source.crawl_mode != "disabled")
            .group_by(bindings.c.company_id).subquery()
        )
        active = RefreshJob.state.in_(ACTIVE_STATES)
        candidate = (
            sa.select(RefreshJob.id.label("job_id"))
            .where(RefreshJob.company_id == scope.c.company_id, sa.or_(active, sa.and_(
                RefreshJob.finished_at >= created_at,
                RefreshJob.binding_ids.contains(scope.c.binding_ids),
            )))
            .order_by(active.desc(), RefreshJob.finished_at.desc(), RefreshJob.id)
            .limit(1).lateral()
        )
        return self.session.execute(
            sa.select(scope.c.company_id, scope.c.binding_ids, candidate.c.job_id)
            .outerjoin(candidate, sa.true()),
        ).tuples().all()

    def _complete(self, run: WeeklyRun, jobs: list[RefreshJob]) -> None:
        observed = self.jobs.statuses(jobs)
        changed = set()
        new_companies = set()
        merged = set()
        errors = []
        review_count = 0
        for job in observed:
            if job.company_id is not None and any(result.changed for result in job.results):
                changed.add(str(job.company_id))
            for result in job.results:
                new_companies.update(map(str, result.new_company_ids))
                merged.update(map(str, result.merged_company_ids))
                if result.changed:
                    changed.update(map(str, result.merged_company_ids))
                review_count += result.review_count
                if result.error:
                    errors.append({
                        "job_id": str(job.id), "target_id": str(result.target_id), "code": result.error,
                        "url": result.url, "http_status": result.http_status,
                    })
            if job.error:
                errors.append({"job_id": str(job.id), "code": job.error})
        run.summary = {
            "checked_companies": len({job.company_id for job in observed if job.company_id is not None}),
            "changed_companies": len(changed),
            "changed_company_ids": sorted(changed),
            "new_companies": len(new_companies),
            "new_company_ids": sorted(new_companies),
            "merged_companies": len(merged),
            "merged_company_ids": sorted(merged),
            "review_count": review_count,
            "discovery_sources": sum(job.kind == JobKind.DISCOVERY for job in observed),
            "source_errors": errors,
        }
        run.state = JobState.SUCCEEDED
        if errors:
            any_success = any(job.state in (JobState.SUCCEEDED, JobState.PARTIAL) for job in observed)
            run.state = JobState.PARTIAL if any_success else JobState.FAILED
        run.finished_at = self.jobs.now()

    def get(self, run_id: UUID) -> WeeklyStatus | None:
        run = self.session.get(WeeklyRun, run_id)
        return _status(run) if run is not None else None
