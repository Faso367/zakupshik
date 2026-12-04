from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse

from goulash.api.client_identity import client_identity
from goulash.api.routers.catalog import CatalogRoute
from goulash.api.routers.session import DB, NO_STORE, require_csrf
from goulash.api.schemas.catalog import CatalogError
from goulash.api.schemas.refresh import RefreshJobResponse
from goulash.application.refresh import (
    CompanyNotFound,
    NothingToRefresh,
    RefreshInitiatorLimited,
    RefreshJobNotFound,
    RefreshQueueFull,
    RefreshRateLimited,
    read_refresh,
    request_refresh,
)
from goulash.application.session import BrowserSession
from goulash.infrastructure.postgres.jobs import PostgresRefreshJobs

router = APIRouter(tags=["refresh"], route_class=CatalogRoute)

_JOB_LOCATION_SCHEMA = {
    "type": "string",
    "pattern": r"^/api/refresh-jobs/[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$",
}


def _error(status: int, code: str, message: str, headers: dict | None = None) -> JSONResponse:
    return JSONResponse(
        status_code=status, content={"error": {"code": code, "message": message}},
        headers={**NO_STORE, **(headers or {})},
    )


@router.post(
    "/suppliers/{id}/refresh",
    status_code=202,
    response_model=RefreshJobResponse,
    responses={
        202: {"headers": {"Location": {
            "description": "Адрес для опроса поставленного или уже выполняющегося задания.",
            "required": True,
            "schema": _JOB_LOCATION_SCHEMA,
        }}},
        404: {"model": CatalogError},
        409: {"model": CatalogError},
        429: {"model": CatalogError, "headers": {"Location": {
            "description": "Адрес последнего задания при refresh_rate_limited. "
            "При refresh_initiator_limited и refresh_queue_full адреса нет.",
            "schema": _JOB_LOCATION_SCHEMA,
        }}},
    },
    response_model_exclude_unset=True,
)
def queue_refresh(
    id: UUID, db: DB, request: Request, response: Response,
    current: Annotated[BrowserSession, Depends(require_csrf)],
) -> RefreshJobResponse | JSONResponse:
    initiator = f"buyer:{current.buyer.id}" if current.buyer else f"guest:{client_identity(request)}"
    try:
        job = request_refresh(PostgresRefreshJobs(db), id, initiator=initiator)
        db.commit()
    except CompanyNotFound:
        return _error(404, "supplier_not_found", "Карточка поставщика не найдена.")
    except NothingToRefresh:
        return _error(409, "source_not_registered", "Нет подключённого источника.")
    except RefreshRateLimited as exc:
        return _error(429, "refresh_rate_limited", "Подождите перед повторной проверкой.", {
            "Retry-After": str(exc.retry_after), "Location": f"/api/refresh-jobs/{exc.job_id}",
        })
    except RefreshInitiatorLimited as exc:
        db.rollback()
        return _error(429, "refresh_initiator_limited", "Слишком много обновлений. Попробуйте позже.", {
            "Retry-After": str(exc.retry_after),
        })
    except RefreshQueueFull as exc:
        db.rollback()
        return _error(429, "refresh_queue_full", "Очередь обновлений заполнена. Попробуйте позже.", {
            "Retry-After": str(exc.retry_after),
        })
    response.headers.update(NO_STORE)
    response.headers["Location"] = f"/api/refresh-jobs/{job.id}"
    return RefreshJobResponse.from_status(job)


@router.get(
    "/refresh-jobs/{job_id}",
    response_model=RefreshJobResponse,
    responses={404: {"model": CatalogError}},
    response_model_exclude_unset=True,
)
def get_refresh(job_id: UUID, db: DB, response: Response) -> RefreshJobResponse | JSONResponse:
    try:
        job = read_refresh(PostgresRefreshJobs(db), job_id)
    except RefreshJobNotFound:
        return _error(404, "refresh_job_not_found", "Задание не найдено.")
    response.headers.update(NO_STORE)
    return RefreshJobResponse.from_status(job)
