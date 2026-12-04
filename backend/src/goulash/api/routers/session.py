"""Browser sessions and reusable authentication dependencies."""

import re
from collections.abc import Awaitable, Callable
from hmac import compare_digest
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.orm import Session

from goulash.api.client_identity import client_identity
from goulash.api.dependencies import get_db
from goulash.api.errors import validation_error_response
from goulash.api.schemas.catalog import CatalogError, ErrorDetails
from goulash.api.schemas.session import BuyerResponse, SessionResponse, SignIn
from goulash.application.session import (
    GUEST_LIFETIME,
    SESSION_LIFETIME,
    BrowserSession,
    Buyer,
    InvalidCredentials,
    InvalidSession,
    LoginRateLimited,
    guest_session,
    resolve_session,
    sign_in,
    sign_out,
)
from goulash.infrastructure.postgres.session import PostgresSessionStore

NO_STORE = {"Cache-Control": "no-store"}
CSRF_HEADER = "X-CSRF-Token"
_COOKIE_TOKEN = re.compile(r"[ag]\.[A-Za-z0-9_-]{43}", re.ASCII)


class _SessionRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        handler = super().get_route_handler()

        async def route(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError as exc:
                return validation_error_response(
                    exc.errors(), fallback_code="invalid", public_fields=frozenset({"username", "password"}),
                )

        return route


router = APIRouter(tags=["session"], route_class=_SessionRoute)
DB = Annotated[Session, Depends(get_db)]


def _cookie_name(request: Request) -> str:
    return "__Host-goulash_session" if request.url.scheme == "https" else "goulash_session"


def current_session(request: Request, db: DB) -> BrowserSession | None:
    token = request.cookies.get(_cookie_name(request))
    if token is None or _COOKIE_TOKEN.fullmatch(token) is None:
        return None
    return resolve_session(PostgresSessionStore(db), token)


CurrentSession = Annotated[BrowserSession | None, Depends(current_session)]


def optional_buyer(session: CurrentSession) -> Buyer | None:
    return session.buyer if session else None


def require_buyer(buyer: Annotated[Buyer | None, Depends(optional_buyer)]) -> Buyer:
    if buyer is None:
        raise HTTPException(401, detail="buyer_required", headers=NO_STORE)
    return buyer


BuyerRequired = Annotated[Buyer, Depends(require_buyer)]


def require_csrf(
    session: CurrentSession,
    csrf: Annotated[str | None, Header(alias=CSRF_HEADER, description="Token from /api/session")] = None,
) -> BrowserSession:
    if (
        session is None
        or csrf is None
        or re.fullmatch(r"[a-f0-9]{64}", csrf, re.ASCII) is None
        or not compare_digest(session.csrf_token, csrf)
    ):
        raise HTTPException(403, detail="invalid_csrf", headers=NO_STORE)
    return session


def require_buyer_csrf(buyer: BuyerRequired, _session: Annotated[BrowserSession, Depends(require_csrf)]) -> Buyer:
    return buyer


def _respond(
    request: Request, response: Response, session: BrowserSession, *, set_cookie: bool
) -> SessionResponse:
    response.headers.update(NO_STORE)
    if set_cookie:
        lifetime = SESSION_LIFETIME if session.buyer else GUEST_LIFETIME
        response.set_cookie(
            _cookie_name(request),
            session.token,
            max_age=int(lifetime.total_seconds()),
            httponly=True,
            samesite="lax",
            secure=request.url.scheme == "https",
        )
    return SessionResponse(
        buyer=BuyerResponse.model_validate(session.buyer) if session.buyer else None,
        csrf_token=session.csrf_token,
    )


@router.get("/session", summary="Read the buyer and get a CSRF token")
def get_session(request: Request, response: Response, session: CurrentSession) -> SessionResponse:
    return _respond(request, response, session or guest_session(), set_cookie=session is None)


@router.post(
    "/session", summary="Sign in and rotate the session cookie and CSRF token",
    response_model=SessionResponse,
    responses={429: {"model": CatalogError, "description": "Слишком много попыток входа."}},
)
def post_session(
    request: Request, response: Response, body: SignIn, db: DB,
    current: Annotated[BrowserSession, Depends(require_csrf)],
) -> SessionResponse | JSONResponse:
    try:
        session = sign_in(
            PostgresSessionStore(db), current, body.username, body.password.get_secret_value(),
            client=client_identity(request),
        )
    except LoginRateLimited as exc:
        error = CatalogError(error=ErrorDetails(
            code="login_rate_limited", message="Слишком много попыток входа. Попробуйте позже.",
        ))
        return JSONResponse(
            status_code=429, content=error.model_dump(mode="json"),
            headers={**NO_STORE, "Retry-After": str(exc.retry_after)},
        )
    except InvalidCredentials:
        raise HTTPException(401, detail="invalid_credentials", headers=NO_STORE) from None
    except InvalidSession:
        raise HTTPException(403, detail="invalid_csrf", headers=NO_STORE) from None
    return _respond(request, response, session, set_cookie=True)


@router.delete("/session", summary="Revoke the current buyer session and return a guest token")
def delete_session(
    request: Request, response: Response, db: DB, current: Annotated[BrowserSession, Depends(require_csrf)],
) -> SessionResponse:
    return _respond(request, response, sign_out(PostgresSessionStore(db), current), set_cookie=True)
