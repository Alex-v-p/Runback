"""A database belongs to a real library or to one demo library, never to two."""

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from runback.core.config import DemoLibrary, LibraryMode, get_settings
from runback.core.errors import StartupRefused
from runback.core.models import AppSetting

LIBRARY_MODE_KEY = "library_mode"
DEMO_LIBRARY_KEY = "demo_library"


def ensure_library_mode(db: Session, mode: LibraryMode) -> None:
    """Stamps the mode on the first start; afterwards refuses to start in the other mode.

    A demo also stamps which demo library it holds, and refuses to start with another one.
    """
    stamped = _stamp_once(db, LIBRARY_MODE_KEY, mode)

    if stamped != mode:
        raise StartupRefused(
            f"This database holds a {stamped} library, but RUNBACK_MODE is {mode}. "
            "Point RUNBACK_DATABASE_URL at another database or change RUNBACK_MODE."
        )

    if mode == "demo":
        _ensure_demo_library(db, get_settings().demo_library)


def _ensure_demo_library(db: Session, library: DemoLibrary) -> None:
    # The demo volume has a marker too, but it can be removed without the database. The libraries
    # share files, so a second one would be merged into the records of the first.
    stamped = _stamp_once(db, DEMO_LIBRARY_KEY, library)

    if stamped != library:
        raise StartupRefused(
            f"This database holds the {stamped} demo library, but RUNBACK_DEMO_LIBRARY is {library}. "
            "Change it back, use another stack, or remove this one with all its volumes first."
        )


def _stamp_once(db: Session, key: str, value: str) -> str:
    """Saves the value unless there is one already, and returns the saved one."""
    # The API and the worker may both be the first: the loser of the race reads the winner's stamp.
    db.execute(insert(AppSetting).values(key=key, value=value).on_conflict_do_nothing())

    return str(db.get_one(AppSetting, key).value)
