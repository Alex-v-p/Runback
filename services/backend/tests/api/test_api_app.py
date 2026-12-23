import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from runback.api.app import create_app
from runback.core.config import get_settings
from runback.core.db import configure_database, create_database_engine
from runback.core.errors import StartupRefused


def test_the_api_starts_in_the_mode_of_the_database_only(committed_database, monkeypatch):
    with TestClient(create_app()) as client:
        assert client.get("/api/health").json() == {"status": "ok"}

    monkeypatch.setenv("RUNBACK_MODE", "real")
    get_settings.cache_clear()

    with pytest.raises(StartupRefused), TestClient(create_app()):
        pass


def test_health_reports_a_database_that_does_not_answer(client: TestClient):
    # Port 1 refuses connections at once.
    configure_database(create_database_engine("postgresql+psycopg://nobody@127.0.0.1:1/none"))

    response = client.get("/api/health")

    assert response.status_code == 503
    assert response.json()["code"] == "database_unavailable"


def test_the_api_does_not_start_without_its_database(monkeypatch):
    monkeypatch.setenv("RUNBACK_DATABASE_URL", "postgresql+psycopg://nobody@127.0.0.1:1/none")
    get_settings.cache_clear()

    with pytest.raises(OperationalError), TestClient(create_app()):
        pass


def test_app_info_describes_the_library(signed_in_client: TestClient):
    info = signed_in_client.get("/api/app-info").json()

    assert info["mode"] == "demo"
    assert info["time_zone"] == "Europe/Brussels"
    assert info["version"]
