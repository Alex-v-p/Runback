"""The media worker process: `python -m runback.worker`."""

import logging
import os
import signal
import socket
import sys
import threading

from sqlalchemy.exc import OperationalError

# Before any thread starts: a job row refers to the tables of other features, and SQLAlchemy can only
# save it when all their models are loaded.
import runback.features  # noqa: F401
from runback.core.config import Settings, get_settings
from runback.core.db import configure_database, create_database_engine, session_scope
from runback.core.errors import StartupRefused
from runback.core.library_mode import ensure_library_mode
from runback.core.logs import configure_logging
from runback.demo.service import ensure_sources_match_mode
from runback.jobs.runner import remove_abandoned_scratch
from runback.sources.mounts import ensure_sources_are_read_only
from runback.worker.loop import Worker

logger = logging.getLogger("runback.worker")

DATABASE_WAIT_SECONDS = 5.0


def main() -> int:
    configure_logging()
    settings = get_settings()
    configure_database(create_database_engine(settings.database_url.get_secret_value()))

    stop = threading.Event()

    for stop_signal in (signal.SIGTERM, signal.SIGINT):
        signal.signal(stop_signal, lambda _number, _frame: _set_from_signal(stop))

    try:
        # First: a wrong mount must not stamp the database with its mode.
        ensure_sources_match_mode(settings)
        ensure_sources_are_read_only(settings)

        if not prepare_database(settings, stop):
            return 0
    except StartupRefused as refusal:
        logger.error("%s", refusal)
        return 1

    worker = Worker(
        name=f"{socket.gethostname()}:{os.getpid()}",
        concurrency=settings.worker_concurrency,
        scratch_root=settings.scratch_dir,
        stop=stop,
    )

    logger.info("Worker started for a %s library", settings.mode)
    worker.run()
    logger.info("Worker stopped")

    return 0


def prepare_database(settings: Settings, stop: threading.Event) -> bool:
    """Waits for the database when it is down. False when the worker was stopped meanwhile."""
    while not stop.is_set():
        try:
            with session_scope() as session:
                ensure_library_mode(session, settings.mode)

            remove_abandoned_scratch(settings.scratch_dir)
            return True
        except OperationalError:
            logger.warning("The database is not reachable, trying again")
            stop.wait(DATABASE_WAIT_SECONDS)

    return False


def _set_from_signal(stop: threading.Event) -> None:
    # In a thread of its own: a signal interrupts the main thread, perhaps right inside `stop.wait`,
    # and setting the event there could wait forever for the lock that the main thread holds.
    threading.Thread(target=stop.set).start()


if __name__ == "__main__":
    sys.exit(main())
