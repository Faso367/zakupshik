"""Public refresh operations and immutable inputs handed to a collector."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Literal, Protocol
from uuid import UUID

from goulash.application.catalog import DisputedFact, Evidence

FactOutcomeStatus = Literal["confirmed", "changed", "stale", "withdrawn", "disputed"]


class JobState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"


class JobKind(StrEnum):
    REFRESH = "refresh"
    DISCOVERY = "discovery"


@dataclass(frozen=True)
class ConfirmedFact:
    value: object
    last_confirmed_at: datetime
    evidence: Evidence | None = None


@dataclass(frozen=True)
class FactOutcome:
    offer_id: UUID
    kind: str
    url: str
    status: FactOutcomeStatus
    current: ConfirmedFact | None
    previous: ConfirmedFact | None = None
    disputed: DisputedFact | None = None


@dataclass(frozen=True)
class SourceResult:
    target_id: UUID
    error: str | None = None
    changed: bool = False
    new_company_ids: tuple[UUID, ...] = ()
    merged_company_ids: tuple[UUID, ...] = ()
    review_count: int = 0
    url: str | None = None
    last_success_at: datetime | None = None
    http_status: int | None = None
    facts: tuple[FactOutcome, ...] = ()
    retry_after: timedelta | None = None
    discovery_key: str | None = None


@dataclass(frozen=True)
class JobStatus:
    id: UUID
    kind: JobKind
    state: JobState
    company_id: UUID | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    attempt_count: int
    results: tuple[SourceResult, ...]
    error: str | None


@dataclass(frozen=True)
class SourceTarget:
    id: UUID
    code: str
    adapter: str
    kind: str
    allowed_hosts: tuple[str, ...]
    crawl_mode: str
    discovery_url: str | None


@dataclass(frozen=True)
class BindingTarget:
    id: UUID
    source: SourceTarget
    company_id: UUID
    offer_id: UUID | None
    url: str
    external_keys: tuple[str, ...]


@dataclass(frozen=True)
class Lease:
    job_id: UUID
    token: UUID
    bindings: tuple[BindingTarget, ...] = ()
    discovery_source: SourceTarget | None = None


@dataclass(frozen=True)
class CollectionFailure:
    code: str
    retry_after: timedelta | None = None
    http_status: int | None = None
    url: str | None = None


class CompanyNotFound(Exception):
    pass


class NothingToRefresh(Exception):
    pass


class RefreshRateLimited(Exception):
    def __init__(self, job_id: UUID, retry_after: int):
        self.job_id = job_id
        self.retry_after = retry_after


class RefreshInitiatorLimited(Exception):
    def __init__(self, retry_after: int):
        self.retry_after = retry_after


class RefreshQueueFull(Exception):
    def __init__(self, retry_after: int):
        self.retry_after = retry_after


class RefreshJobNotFound(Exception):
    pass


class RefreshJobs(Protocol):
    def enqueue(self, company_id: UUID, *, initiator: str) -> JobStatus: ...

    def get(self, job_id: UUID) -> JobStatus | None: ...


def request_refresh(jobs: RefreshJobs, company_id: UUID, *, initiator: str) -> JobStatus:
    return jobs.enqueue(company_id, initiator=initiator)


def read_refresh(jobs: RefreshJobs, job_id: UUID) -> JobStatus:
    job = jobs.get(job_id)
    if job is None:
        raise RefreshJobNotFound(job_id)
    return job
