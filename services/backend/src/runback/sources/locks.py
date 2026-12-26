"""One scan at a time, and no owner decision about paths while one is running.

A scan compares all datasets with each other, because files move between them. Two scans at once, or
a path that changes halfway, would make it draw the wrong conclusions.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager

from sqlalchemy import Connection, func, select
from sqlalchemy.orm import Session

from runback.core.db import new_session
from runback.core.errors import Conflict

# Any fixed number that no other advisory lock of the app uses.
SCAN_LOCK_KEY = 0x72756E6261636B01


@contextmanager
def scan_lock(wait: Callable[[], None]) -> Iterator[None]:
    """Holds the lock on a connection of its own, for as long as the scan takes.

    `wait` is called between tries: it sleeps, and raises when the job has to stop. When the process
    dies, PostgreSQL drops the connection and with it the lock.
    """
    with new_session() as session:
        bind = session.get_bind()

    if isinstance(bind, Connection):
        # Tests: every session shares this one connection.
        with _held(bind, wait):
            yield

        return

    # Autocommit: an open transaction for the length of a scan would hold back database clean-up.
    with (
        bind.connect().execution_options(isolation_level="AUTOCOMMIT") as connection,
        _held(connection, wait),
    ):
        yield


@contextmanager
def _held(connection: Connection, wait: Callable[[], None]) -> Iterator[None]:
    while not connection.scalar(select(func.pg_try_advisory_lock(SCAN_LOCK_KEY))):
        wait()

    try:
        yield
    finally:
        connection.execute(select(func.pg_advisory_unlock(SCAN_LOCK_KEY)))


def require_no_scan(db: Session) -> None:
    """Keeps scans out until the caller's transaction ends."""
    if not db.scalar(select(func.pg_try_advisory_xact_lock(SCAN_LOCK_KEY))):
        raise Conflict(
            "Runback is scanning your folders right now. Try again when it is done.", code="scan_running"
        )
