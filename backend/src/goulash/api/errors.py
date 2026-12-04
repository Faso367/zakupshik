"""Shared public error responses for FastAPI and OpenAPI."""

import logging
from http import HTTPStatus

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError, TimeoutError
from starlette.exceptions import HTTPException

from goulash.api.schemas.catalog import CatalogError, ErrorDetails, ErrorField

logger = logging.getLogger(__name__)

NO_STORE = "no-store"
VALIDATION_MESSAGE = "Проверьте параметры запроса."
DATABASE_UNAVAILABLE = "Не удалось обратиться к базе данных. Повторите запрос."
DATABASE_RESPONSE = {"model": CatalogError, "description": DATABASE_UNAVAILABLE}

_HTTP_MESSAGES = {
    "buyer_required": "Войдите как закупщик.",
    "invalid_credentials": "Неверные учётные данные.",
    "invalid_csrf": "Обновите сеанс и повторите запрос.",
    "offer_not_found": "Предложение не найдено.",
    "supplier_not_found": "Карточка поставщика не найдена.",
    "supplier_product_not_found": "Товар поставщика не найден.",
    "idempotency_key_conflict": "Ключ запроса уже использован для других данных.",
}
_DEFAULT_ERRORS = {
    400: ("bad_request", "Некорректный запрос."),
    401: ("unauthorized", "Требуется вход."),
    403: ("forbidden", "Действие недоступно."),
    404: ("not_found", "Запрошенный ресурс не найден."),
    405: ("method_not_allowed", "Метод не поддерживается."),
    409: ("conflict", "Запрос конфликтует с текущим состоянием."),
    422: ("validation_error", VALIDATION_MESSAGE),
    503: ("database_unavailable", DATABASE_UNAVAILABLE),
}
_VALIDATION_CODES = {
    "greater_than": "positive_required",
    "greater_than_equal": "nonnegative_required",
    "missing": "required",
    "extra_forbidden": "unknown_parameter",
}
# HTTPException and dependency responses may not be declared on their routers.
_OPERATION_ERRORS = {
    ("/api/session", "post"): (401, 403),
    ("/api/session", "delete"): (403,),
    ("/api/me/selection", "get"): (401,),
    ("/api/me/selection/compare", "get"): (401,),
    ("/api/me/selection/items/{offer_id}", "put"): (401, 403, 404),
    ("/api/me/selection/items/{offer_id}", "delete"): (401, 403),
    ("/api/supplier-products/{id}/contact-status", "put"): (401, 403, 404),
    ("/api/categories", "post"): (401, 403),
    ("/api/candidates", "post"): (401, 403, 404),
    ("/api/suppliers/{id}/comments", "get"): (404,),
    ("/api/suppliers/{id}/comments", "post"): (403, 404, 409),
    ("/api/suppliers/{id}/refresh", "post"): (403, 404, 409),
    ("/api/refresh-jobs/{job_id}", "get"): (404,),
}


def _response(
    status: int, code: str, message: str, *,
    fields: list[ErrorField] | None = None, headers: dict[str, str] | None = None,
) -> JSONResponse:
    error = CatalogError(error=ErrorDetails(code=code, message=message, fields=fields))
    response = JSONResponse(status_code=status, content=error.model_dump(mode="json"), headers=headers)
    response.headers["Cache-Control"] = NO_STORE
    return response


def validation_error_response(
    errors: list[dict], *, fallback_code: str | None = None,
    field_messages: dict[str, str] | None = None, public_fields: frozenset[str] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    # Pydantic's input, message and exception context can contain submitted values.
    fields = []
    for item in errors:
        if not isinstance(item, dict):
            continue
        location = item.get("loc") or ("request",)
        field = (item.get("ctx") or {}).get("field") or str(location[-1])
        if public_fields is not None and field not in public_fields:
            field = str(location[0])
        error_type = item.get("type", "invalid")
        # Missing fields share a code. Published codes for invalid form values
        # (for example a blank comment) take precedence over generic aliases.
        code = _VALIDATION_CODES.get(error_type, error_type)
        if fallback_code is not None and error_type != "missing":
            code = fallback_code
        fields.append(ErrorField(field=field, code=code))
    message = next(
        (field_messages[field.field] for field in fields if field_messages and field.field in field_messages),
        VALIDATION_MESSAGE,
    )
    return _response(422, "validation_error", message, fields=fields, headers=headers)


async def _validation_error(request: Request, exc: RequestValidationError) -> Response:
    return validation_error_response(exc.errors())


async def _http_error(request: Request, exc: HTTPException) -> Response:
    if exc.status_code == 422 and isinstance(exc.detail, list):
        return validation_error_response(exc.detail, headers=exc.headers)
    code, message = _DEFAULT_ERRORS.get(exc.status_code, ("http_error", "Запрос не выполнен."))
    if isinstance(exc.detail, str) and exc.detail in _HTTP_MESSAGES:
        code, message = exc.detail, _HTTP_MESSAGES[exc.detail]
    return _response(exc.status_code, code, message, headers=exc.headers)


async def _database_error(request: Request, exc: DBAPIError | TimeoutError) -> Response:
    logger.warning("Database request failed (%s)", type(exc).__name__)
    return _response(503, "database_unavailable", DATABASE_UNAVAILABLE)


def _error_doc(status: int) -> dict:
    return {
        "description": _DEFAULT_ERRORS.get(status, ("", HTTPStatus(status).phrase))[1],
        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/CatalogError"}}},
    }


def install_http_errors(app: FastAPI) -> None:
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(HTTPException, _http_error)
    app.add_exception_handler(DBAPIError, _database_error)
    app.add_exception_handler(TimeoutError, _database_error)

    @app.middleware("http")
    async def api_cache_control(request: Request, call_next) -> Response:
        response = await call_next(request)
        if request.url.path == "/api" or request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = NO_STORE
        return response

    original_openapi = app.openapi

    def openapi() -> dict:
        if app.openapi_schema is not None:
            return app.openapi_schema
        schema = original_openapi()
        for path, operations in schema["paths"].items():
            for method, operation in operations.items():
                responses = operation.get("responses", {})
                for status in _OPERATION_ERRORS.get((path, method), ()):
                    responses.setdefault(str(status), _error_doc(status))
                validation = responses.get("422", {}).get("content", {}).get("application/json", {}).get("schema", {})
                if validation.get("$ref") == "#/components/schemas/HTTPValidationError":
                    responses["422"] = _error_doc(422)
                for status, entry in responses.items():
                    if status.isdecimal() and int(status) >= 400:
                        entry.setdefault("headers", {})["Cache-Control"] = {
                            "description": "Ответ не сохраняется в кэше.",
                            "schema": {"type": "string", "enum": [NO_STORE]},
                        }
                    if status == "429":
                        entry["headers"].setdefault("Retry-After", {
                            "description": "Сколько секунд подождать перед повторным запросом.",
                            "required": True,
                            "schema": {"type": "integer", "minimum": 1},
                        })
        return schema

    app.openapi = openapi
