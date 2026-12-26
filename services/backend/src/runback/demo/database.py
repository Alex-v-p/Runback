"""What the demo commands that use the database have in common: they run on a demo database only."""

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from runback import features
from runback.core.config import get_settings
from runback.core.db import configure_database, create_database_engine, session_scope
from runback.core.errors import StartupRefused
from runback.core.library_mode import ensure_library_mode
from runback.demo.proof import DemoRefused
from runback.demo.service import DEMO_SHARES
from runback.sources.models import Source


@contextmanager
def connected() -> Iterator[None]:
    """Sets the database up for a command; the API and the worker do this when they start."""
    # Loading the features registers every table and every undo.
    assert features.JOB_HANDLERS
    engine = create_database_engine(get_settings().database_url.get_secret_value())
    configure_database(engine)

    try:
        with session_scope() as db:
            require_demo_database(db)

        yield
    finally:
        engine.dispose()


def require_demo_database(db: Session) -> None:
    try:
        ensure_library_mode(db, get_settings().mode)
    except StartupRefused as refusal:
        raise DemoRefused(str(refusal)) from refusal


def demo_source_ids(db: Session) -> list[UUID]:
    """The sources that the demo registered itself, in a fixed order. Nothing the owner added."""
    roots = DEMO_SHARES[get_settings().demo_library].roots
    sources = db.scalars(
        select(Source)
        .where(Source.origin == "demo", Source.root_path.in_(roots), Source.removed_at.is_(None))
        .order_by(Source.root_path)
    )
    found = [source.id for source in sources]

    if not found:
        raise DemoRefused("The demo sources are not there. Start the app and let it check them first.")

    return found
