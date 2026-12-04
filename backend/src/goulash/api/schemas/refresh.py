from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from goulash.api.schemas.catalog import DisputedFactResponse, Evidence
from goulash.application.refresh import FactOutcomeStatus, JobState, JobStatus


class SourceErrorResponse(BaseModel):
    code: str
    http_status: int | None = None


class RefreshSourceResponse(BaseModel):
    url: str
    status: Literal["succeeded", "failed"]
    last_success_at: datetime | None
    error: SourceErrorResponse | None = None


class SnapshotResponse(BaseModel):
    value: object
    last_confirmed_at: datetime
    evidence: Evidence | None = Field(default=None, exclude_if=lambda value: value is None)


class FactOutcomeResponse(BaseModel):
    offer_id: UUID
    kind: str
    url: str
    status: FactOutcomeStatus
    current_value: object
    last_confirmed_at: datetime | None
    previous: SnapshotResponse | None = None
    evidence: Evidence | None = Field(
        default=None, exclude_if=lambda value: value is None,
        description="Witness for current_value. Its URL may belong to a different source from the refreshed page.",
    )
    disputed: DisputedFactResponse | None = Field(
        default=None, exclude_if=lambda value: value is None,
        description="Active observations for this fact when status is disputed.",
    )


class RefreshJobResponse(BaseModel):
    id: UUID
    supplier_id: UUID
    status: JobState
    sources: list[RefreshSourceResponse]
    finished_at: datetime | None = None
    last_success_at: datetime | None = None
    fact_outcomes: list[FactOutcomeResponse] = []

    @classmethod
    def from_status(cls, job: JobStatus) -> "RefreshJobResponse":
        assert job.company_id is not None
        response = cls(id=job.id, supplier_id=job.company_id, status=job.state, sources=[])
        if job.finished_at is not None:
            response.finished_at = job.finished_at
        if not job.results:
            return response
        response.last_success_at = max(
            (result.last_success_at for result in job.results if result.last_success_at is not None),
            default=None,
        )
        for result in job.results:
            if result.url is not None:
                source = RefreshSourceResponse(
                    url=result.url, status="succeeded" if result.error is None else "failed",
                    last_success_at=result.last_success_at,
                )
                if result.error:
                    source.error = SourceErrorResponse(code=result.error, http_status=result.http_status)
                response.sources.append(source)
        response.fact_outcomes = []
        for result in job.results:
            for outcome in result.facts:
                fact = FactOutcomeResponse(
                    offer_id=outcome.offer_id, kind=outcome.kind, url=outcome.url, status=outcome.status,
                    current_value=outcome.current.value if outcome.current else None,
                    last_confirmed_at=outcome.current.last_confirmed_at if outcome.current else None,
                    evidence=outcome.current.evidence if outcome.current else None,
                    disputed=outcome.disputed,
                )
                if outcome.previous:
                    fact.previous = SnapshotResponse(
                        value=outcome.previous.value, last_confirmed_at=outcome.previous.last_confirmed_at,
                        evidence=outcome.previous.evidence,
                    )
                response.fact_outcomes.append(fact)
        return response
