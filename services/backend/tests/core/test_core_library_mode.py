import pytest
from sqlalchemy.orm import Session

from runback.core.errors import StartupRefused
from runback.core.library_mode import ensure_library_mode


def test_a_database_keeps_the_mode_of_its_first_start(db: Session):
    ensure_library_mode(db, "demo")
    ensure_library_mode(db, "demo")

    with pytest.raises(StartupRefused):
        ensure_library_mode(db, "real")
