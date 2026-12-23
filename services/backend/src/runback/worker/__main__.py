"""The media worker process: `python -m runback.worker`."""

import logging
import os
import signal
import socket
import sys

from runback.core.config import get_settings
from runback.core.db import configure_database, create_database_engine, session_scope
from runback.core.errors import StartupRefused
from runback.core.library_mode import ensure_library_mode
from runback.worker.loop import WorkerLoop

logger = logging.getLogger("runback.worker")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = get_settings()
    configure_database(create_database_engine(settings.database_url.get_secret_value()))

    try:
        with session_scope() as session:
            ensure_library_mode(session, settings.mode)
    except StartupRefused as refusal:
        logger.error("%s", refusal)
        return 1

    loop = WorkerLoop(
        name=f"{socket.gethostname()}:{os.getpid()}",
        resources=[resource for resource, limit in settings.worker_concurrency.items() if limit > 0],
        scratch_root=settings.scratch_dir,
    )

    for stop_signal in (signal.SIGTERM, signal.SIGINT):
        signal.signal(stop_signal, lambda _number, _frame: loop.stop())

    logger.info("Worker started for a %s library", settings.mode)
    loop.run()
    logger.info("Worker stopped")

    return 0


if __name__ == "__main__":
    sys.exit(main())
