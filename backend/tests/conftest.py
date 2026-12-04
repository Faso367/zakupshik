"""Shared fixtures for API and PostgreSQL integration tests."""

import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import URL, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from goulash.bootstrap import create_db_engine, create_session_factory, database_url_from_env
from goulash.main import create_app

ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


def isolated_test_database_url() -> URL:
    url = database_url_from_env("GOULASH_TEST_DATABASE_URL")
    if not re.fullmatch(r"goulash(?:_[a-z0-9]+)*_test", url.database or ""):
        raise ValueError("GOULASH_TEST_DATABASE_URL must name goulash_test or goulash_<name>_test")
    if os.environ.get("GOULASH_DATABASE_URL"):
        if database_url_from_env("GOULASH_DATABASE_URL").database == url.database:
            raise ValueError("GOULASH_TEST_DATABASE_URL must name a different database from GOULASH_DATABASE_URL")
    return url


@contextmanager
def isolated_test_engine() -> Iterator[Engine]:
    url = isolated_test_database_url()
    schema = f"goulash_test_{uuid4().hex}"
    admin_engine = create_db_engine(url)
    try:
        with admin_engine.begin() as connection:
            if connection.scalar(text("SELECT current_database()")) != url.database:
                raise RuntimeError("The test connection reached a different database than the configured URL")
            connection.execute(CreateSchema(schema))

        try:
            schema_url = url.update_query_dict({"options": f"-csearch_path={schema}"})
            engine = create_db_engine(schema_url)
            try:
                with engine.begin() as connection:
                    if connection.execute(text("SELECT current_database(), current_schema()")).one() != (
                        url.database, schema,
                    ):
                        raise RuntimeError("The test connection did not reach its isolated database schema")
                    config = Config(str(ALEMBIC_INI))
                    config.attributes["connection"] = connection
                    command.upgrade(config, "head")
                yield engine
            finally:
                engine.dispose()
        finally:
            with admin_engine.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True, if_exists=True))
    finally:
        admin_engine.dispose()


@pytest.fixture
def test_engine() -> Iterator[Engine]:
    with isolated_test_engine() as engine:
        yield engine


@pytest.fixture
def db(test_engine: Engine) -> Iterator[Session]:
    with create_session_factory(test_engine)() as session:
        yield session


@pytest.fixture
def app(test_engine: Engine) -> FastAPI:
    return create_app(engine=test_engine)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client
