"""Dependencies shared by FastAPI routers."""

from collections.abc import Iterator

from fastapi import Request
from sqlalchemy.orm import Session


def get_db(request: Request) -> Iterator[Session]:
    """Yield the request's session; writes are committed by their caller."""
    with request.state.session_factory() as session:
        yield session
