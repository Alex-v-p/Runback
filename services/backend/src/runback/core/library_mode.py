"""A database belongs to a demo library or to a real one, never to both."""

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from runback.core.config import LibraryMode
from runback.core.errors import StartupRefused
from runback.core.models import AppSetting

LIBRARY_MODE_KEY = "library_mode"


def ensure_library_mode(db: Session, mode: LibraryMode) -> None:
    """Stamps the mode on the first start; afterwards refuses to start in the other mode."""
    # The API and the worker may both be the first: the loser of the race reads the winner's stamp.
    db.execute(insert(AppSetting).values(key=LIBRARY_MODE_KEY, value=mode).on_conflict_do_nothing())

    stamped = db.get_one(AppSetting, LIBRARY_MODE_KEY).value

    if stamped != mode:
        raise StartupRefused(
            f"This database holds a {stamped} library, but RUNBACK_MODE is {mode}. "
            "Point RUNBACK_DATABASE_URL at another database or change RUNBACK_MODE."
        )
