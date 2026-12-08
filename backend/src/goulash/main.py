"""FastAPI application assembly and operational endpoints."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from goulash.api.dependencies import get_db
from goulash.api.errors import DATABASE_RESPONSE, install_http_errors
from goulash.api.routers import catalog, community, purchase, refresh, selection, session
from goulash.bootstrap import Settings, create_db_engine, create_session_factory

API_PREFIX = "/api"
# The migrations also run outside the installed API package. Keep this release's
# expected revision in sync with them in the PostgreSQL integration test.
SCHEMA_REVISION = "0008"


def create_app(settings: Settings | None = None, *, engine: Engine | None = None) -> FastAPI:
    """Build the HTTP app; an injected engine stays under its caller's ownership."""

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[dict[str, sessionmaker[Session]]]:
        database = engine
        if database is None:
            database = create_db_engine((settings or Settings.from_env()).database_url)
        try:
            yield {"session_factory": create_session_factory(database)}
        finally:
            if engine is None:
                database.dispose()

    app = FastAPI(
        title="API · Маршрут закупок",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=f"{API_PREFIX}/docs",
        openapi_url=f"{API_PREFIX}/openapi.json",
        swagger_ui_oauth2_redirect_url=None,
        redoc_url=None,
    )

    @app.get(f"{API_PREFIX}/health", tags=["operations"])
    def health() -> dict[str, Literal["ok"]]:
        return {"status": "ok"}

    @app.get(
        f"{API_PREFIX}/ready",
        tags=["operations"],
        responses={503: DATABASE_RESPONSE},
    )
    def ready(db: Annotated[Session, Depends(get_db)]) -> dict[str, Literal["ready"]]:
        revisions = db.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
        if revisions != [SCHEMA_REVISION]:
            raise HTTPException(503)
        return {"status": "ready"}

    for router in (catalog.router, session.router, selection.router, community.router, refresh.router, purchase.router):
        app.include_router(router, prefix=API_PREFIX, responses={503: DATABASE_RESPONSE})

    install_http_errors(app)
    return app
