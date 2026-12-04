import pytest
from conftest import isolated_test_database_url

from goulash import main
from goulash.bootstrap import Settings


def test_settings_normalize_to_psycopg_and_hide_the_url(monkeypatch):
    monkeypatch.setenv("GOULASH_DATABASE_URL", "postgresql://dev:secret@localhost/goulash_dev")
    settings = Settings.from_env()
    assert settings.database_url.drivername == "postgresql+psycopg"
    assert settings.database_url.database == "goulash_dev"
    assert "secret" not in repr(settings)


def test_settings_reject_a_database_override(monkeypatch):
    monkeypatch.setenv("GOULASH_DATABASE_URL", "postgresql://localhost/goulash_dev?dbname=other")
    with pytest.raises(ValueError, match="URL path"):
        Settings.from_env()


@pytest.mark.parametrize(
    ("test_url", "application_url", "message"),
    [
        (None, "postgresql:///goulash_dev", "must be set"),
        ("postgresql:///goulash_stage", None, "must name goulash_test"),
        ("sqlite:///goulash_infra_test", None, "must name a PostgreSQL database"),
        ("postgresql:///goulash_infra_test", "postgresql:///goulash_infra_test", "different database"),
    ],
)
def test_test_database_is_explicit_and_separate(monkeypatch, test_url, application_url, message):
    for name, value in (
        ("GOULASH_TEST_DATABASE_URL", test_url),
        ("GOULASH_DATABASE_URL", application_url),
    ):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match=message):
        isolated_test_database_url()


def test_all_required_routers_are_in_openapi_without_database_settings(monkeypatch):
    monkeypatch.delenv("GOULASH_DATABASE_URL", raising=False)
    paths = main.create_app().openapi()["paths"]

    assert {
        "/api/health", "/api/ready", "/api/suppliers", "/api/session",
        "/api/me/selection", "/api/candidates", "/api/refresh-jobs/{job_id}",
    } <= paths.keys()
