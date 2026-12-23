"""Claims jobs and runs them one at a time.

The jobs slice adds concurrency per resource class (`Settings.worker_concurrency`).
"""

import logging
import threading
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path

from runback.core.config import JobResource
from runback.core.db import session_scope
from runback.jobs.leases import claim_next
from runback.jobs.runner import run_claimed_job

logger = logging.getLogger(__name__)

LEASE = timedelta(seconds=60)
IDLE_WAIT_SECONDS = 1.0
FAILURE_WAIT_SECONDS = 5.0


class WorkerLoop:
    def __init__(
        self,
        *,
        name: str,
        resources: Sequence[JobResource],
        scratch_root: Path,
        lease: timedelta = LEASE,
    ) -> None:
        self._name = name
        self._resources = resources
        self._scratch_root = scratch_root
        self._lease = lease
        self._stop = threading.Event()

    def stop(self) -> None:
        """Ends `run` after the current job, which goes back to the queue at its next `check_stop`."""
        self._stop.set()

    def run(self) -> None:
        while not self._stop.is_set():
            try:
                found_work = self.run_once()
            except Exception:
                # Usually the database that is restarting. The lease brings the job back.
                logger.exception("The worker could not claim or finish a job, trying again")
                self._stop.wait(FAILURE_WAIT_SECONDS)
                continue

            if not found_work:
                self._stop.wait(IDLE_WAIT_SECONDS)

    def run_once(self) -> bool:
        """Runs the next job, if there is one."""
        with session_scope() as session:
            claimed = claim_next(session, worker=self._name, resources=self._resources, lease=self._lease)

        if claimed is None:
            return False

        run_claimed_job(
            claimed, scratch_root=self._scratch_root, lease=self._lease, worker_stopping=self._stop
        )
        return True
