from typing import Annotated
from unittest.mock import Mock

from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from goulash.api.dependencies import get_db


def test_operational_api_and_live_openapi(app, client):
    assert client.get("/api/health").json() == {"status": "ok"}
    assert client.get("/api/ready").json() == {"status": "ready"}
    assert client.get("/api/docs").status_code == 200
    assert client.get("/api/openapi.json").json() == app.openapi()


def test_readiness_distinguishes_database_failure(app, client):
    unavailable_db = Mock(spec=Session)
    unavailable_db.execute.side_effect = OperationalError("SELECT 1", None, Exception())
    app.dependency_overrides[get_db] = lambda: unavailable_db

    response = client.get("/api/ready")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"
    assert "SELECT" not in response.text
    assert response.headers["Cache-Control"] == "no-store"
    assert client.get("/api/health").status_code == 200


def test_readiness_requires_migrated_database(client, test_engine):
    with test_engine.begin() as connection:
        connection.execute(text("UPDATE alembic_version SET version_num = 'previous_release'"))
    assert client.get("/api/ready").status_code == 503
    with test_engine.begin() as connection:
        connection.execute(text("DROP TABLE alembic_version"))
    response = client.get("/api/ready")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"
    assert client.get("/api/health").status_code == 200


def test_http_session_sees_committed_data_and_closes_without_commit(app, client, db):
    @app.post("/api/b02-test-probe", include_in_schema=False)
    def write_without_commit(session: Annotated[Session, Depends(get_db)]) -> dict[str, int]:
        committed_value = session.scalar(text("SELECT value FROM b02_probe"))
        session.execute(text("INSERT INTO b02_probe VALUES (99)"))
        return {"value": committed_value, "pid": session.scalar(text("SELECT pg_backend_pid()"))}

    db.execute(text("CREATE TABLE b02_probe (value INTEGER NOT NULL)"))
    db.execute(text("INSERT INTO b02_probe VALUES (42)"))
    db.commit()

    fixture_connection_pid = db.scalar(text("SELECT pg_backend_pid()"))
    response = client.post("/api/b02-test-probe")

    assert response.status_code == 200
    assert response.json()["value"] == 42
    assert response.json()["pid"] != fixture_connection_pid
    assert db.scalars(text("SELECT value FROM b02_probe")).all() == [42]


def test_application_error_responses_match_openapi(client):
    checks = [
        ("GET", "/api/me/selection", "/api/me/selection", None, 401, "buyer_required"),
        ("POST", "/api/session", "/api/session", {"username": "anna", "password": "do-not-echo"}, 403, "invalid_csrf"),
        ("GET", "/api/refresh-jobs/not-a-uuid", "/api/refresh-jobs/{job_id}", None, 422, "validation_error"),
        ("GET", "/api/refresh-jobs/00000000-0000-4000-8000-000000000001",
         "/api/refresh-jobs/{job_id}", None, 404, "refresh_job_not_found"),
    ]
    openapi = client.get("/api/openapi.json").json()
    for method, url, path, body, status, code in checks:
        response = client.request(method, url, json=body)
        assert response.status_code == status
        error = response.json()["error"]
        assert error["code"] == code
        assert ("fields" in error) == (status == 422)
        assert "do-not-echo" not in response.text
        assert response.headers["Cache-Control"] == "no-store"
        declared = openapi["paths"][path][method.lower()]["responses"][str(status)]
        assert declared["content"]["application/json"]["schema"]["$ref"] == "#/components/schemas/CatalogError"
        assert declared["headers"]["Cache-Control"]["schema"]["enum"] == ["no-store"]


def test_closing_one_client_preserves_other_client_lifespans(app):
    with TestClient(app) as first:
        with TestClient(app) as second:
            assert second.get("/api/ready").status_code == 200
        assert first.get("/api/ready").status_code == 200
