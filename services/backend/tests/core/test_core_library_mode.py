import pytest
from sqlalchemy.orm import Session

from runback.core.config import get_settings
from runback.core.errors import StartupRefused
from runback.core.library_mode import ensure_library_mode


def test_a_database_keeps_the_mode_of_its_first_start(db: Session):
    ensure_library_mode(db, "demo")
    ensure_library_mode(db, "demo")

    with pytest.raises(StartupRefused):
        ensure_library_mode(db, "real")


def test_a_database_keeps_the_demo_library_of_its_first_start(db: Session, monkeypatch):
    ensure_library_mode(db, "demo")

    monkeypatch.setenv("RUNBACK_DEMO_LIBRARY", "signal-ridge")
    get_settings.cache_clear()

    with pytest.raises(StartupRefused, match="holds the mixed-smb demo library"):
        ensure_library_mode(db, "demo")
