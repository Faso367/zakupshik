"""Configuration and construction of synchronous database dependencies."""

import os
from dataclasses import dataclass, field

from sqlalchemy import URL, create_engine, make_url
from sqlalchemy.engine import Engine
from sqlalchemy.exc import ArgumentError
from sqlalchemy.orm import Session, sessionmaker


@dataclass(frozen=True)
class Settings:
    database_url: URL = field(repr=False)

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(database_url_from_env("GOULASH_DATABASE_URL"))


def database_url_from_env(variable: str) -> URL:
    value = os.environ.get(variable)
    if not value:
        raise ValueError(f"{variable} must be set")
    try:
        url = make_url(value)
    except (ArgumentError, ValueError):
        raise ValueError(f"{variable} must be a PostgreSQL connection URL") from None
    if url.drivername not in {"postgresql", "postgresql+psycopg"} or not url.database:
        raise ValueError(f"{variable} must name a PostgreSQL database and use psycopg")
    if "dbname" in url.query:
        raise ValueError(f"{variable} must name the database in the URL path")
    return url.set(drivername="postgresql+psycopg")


def create_db_engine(database_url: URL) -> Engine:
    return create_engine(
        database_url,
        pool_pre_ping=True,
        pool_timeout=5,
        connect_args={"connect_timeout": 5},
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)
