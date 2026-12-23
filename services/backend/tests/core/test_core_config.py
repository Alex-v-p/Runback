from pathlib import Path

import pytest
from pydantic import ValidationError

from runback.core.config import Settings


def test_defaults_are_enough_for_a_demo():
    settings = Settings()

    assert settings.mode == "demo"
    assert settings.demo_library == "mixed-smb"
    assert settings.timezone == "Europe/Brussels"


def test_demo_library_is_exactly_one_name(monkeypatch):
    monkeypatch.setenv("RUNBACK_DEMO_LIBRARY", "mixed-smb,signal-ridge")

    with pytest.raises(ValidationError):
        Settings()


def test_the_mode_must_be_chosen(monkeypatch):
    monkeypatch.delenv("RUNBACK_MODE")

    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.parametrize("store", ["CACHE", "SAVED"])
def test_a_store_inside_the_sources_is_refused(monkeypatch, stores: Path, store: str):
    monkeypatch.setenv(f"RUNBACK_{store}_DIR", str(stores / "sources" / "store"))

    with pytest.raises(ValidationError, match="overlap"):
        Settings()


def test_sources_inside_a_store_are_refused(monkeypatch, stores: Path):
    monkeypatch.setenv("RUNBACK_SOURCES_ROOT", str(stores / "derived" / "sources"))

    with pytest.raises(ValidationError, match="overlap"):
        Settings()


def test_a_store_that_links_into_the_sources_is_refused(monkeypatch, stores: Path):
    link = stores / "linked-exports"
    link.symlink_to(stores / "sources")
    monkeypatch.setenv("RUNBACK_EXPORTS_DIR", str(link))

    with pytest.raises(ValidationError, match="overlap"):
        Settings()


def test_an_invalid_database_url_is_not_repeated_in_the_error(monkeypatch):
    monkeypatch.setenv("RUNBACK_DATABASE_URL", "mysql://runback:synthetic-pass@db/runback")

    with pytest.raises(ValidationError) as failure:
        Settings()

    assert "synthetic-pass" not in str(failure.value)
