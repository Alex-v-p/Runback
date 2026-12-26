from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from runback.api.app import create_app
from runback.core.config import get_settings
from runback.core.db import configure_database, create_database_engine, session_scope
from runback.core.errors import StartupRefused
from runback.core.library_mode import LIBRARY_MODE_KEY
from runback.core.models import AppSetting
from runback.demo.service import MARKER_NAME, DemoMarker


@pytest.fixture
def demo_sources(stores: Path) -> Path:
    """A sources folder that passes for a finished demo library."""
    sources = stores / "sources"
    (sources / MARKER_NAME).write_text(DemoMarker(library="mixed-smb").model_dump_json(), encoding="utf-8")

    return sources


def test_the_api_starts_in_the_mode_of_the_database_only(committed_database, demo_sources: Path, monkeypatch):
    with TestClient(create_app()) as client:
        assert client.get("/api/health").json() == {"status": "ok"}

    (demo_sources / MARKER_NAME).unlink()
    monkeypatch.setenv("RUNBACK_MODE", "real")
    monkeypatch.setenv("RUNBACK_HOST_SOURCES", "true")
    get_settings.cache_clear()

    with pytest.raises(StartupRefused, match="holds a demo library"), TestClient(create_app()):
        pass


def test_a_demo_on_real_recordings_does_not_touch_the_database(committed_database):
    with pytest.raises(StartupRefused), TestClient(create_app()):
        pass

    with session_scope() as session:
        assert session.get(AppSetting, LIBRARY_MODE_KEY) is None


def test_health_reports_a_database_that_does_not_answer(client: TestClient):
    # Port 1 refuses connections at once.
    configure_database(create_database_engine("postgresql+psycopg://nobody@127.0.0.1:1/none"))

    response = client.get("/api/health")

    assert response.status_code == 503
    assert response.json()["code"] == "database_unavailable"


def test_the_api_does_not_start_without_its_database(demo_sources: Path, monkeypatch):
    monkeypatch.setenv("RUNBACK_DATABASE_URL", "postgresql+psycopg://nobody@127.0.0.1:1/none")
    get_settings.cache_clear()

    with pytest.raises(OperationalError), TestClient(create_app()):
        pass


def test_app_info_describes_the_library(signed_in_client: TestClient):
    info = signed_in_client.get("/api/app-info").json()

    assert info["mode"] == "demo"
    assert info["time_zone"] == "Europe/Brussels"
    assert info["version"]
