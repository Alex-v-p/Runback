"""The worker: takes jobs from the queue and runs several at once, limited per resource class."""

import logging
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import timedelta
from pathlib import Path

# Loads the tables of every feature before a slot starts: a job refers to tables of other features, so
# the first claim after a start would fail while another thread is still importing them.
import runback.features  # noqa: F401
from runback.core.config import JobResource
from runback.core.db import session_scope
from runback.jobs.contracts import LeaseLost
from runback.jobs.leases import ClaimedJob, claim_next, finish_stopped, recover_lost_jobs
from runback.jobs.periodic import enqueue_periodic_jobs
from runback.jobs.runner import limit_lock_wait, remove_abandoned_scratch, run_claimed_job
from runback.worker.health import HEARTBEAT_FILE, beat

logger = logging.getLogger(__name__)

LEASE = timedelta(seconds=60)
IDLE_WAIT_SECONDS = 1.0
FAILURE_WAIT_SECONDS = 5.0
UPKEEP_SECONDS = 5.0

# Together shorter than the worker's `stop_grace_period` in compose.yaml, after which Docker kills it.
STOP_GRACE = timedelta(seconds=20)
HAND_BACK_LOCK_WAIT = timedelta(seconds=1)


class WorkerLoop:
    """One slot: claims jobs and runs them one at a time."""

    def __init__(
        self,
        *,
        name: str,
        resources: Sequence[JobResource],
        scratch_root: Path,
        lease: timedelta = LEASE,
        stop: threading.Event | None = None,
    ) -> None:
        self._name = name
        self._resources = resources
        self._scratch_root = scratch_root
        self._lease = lease
        self._stop = stop or threading.Event()
        self._current: ClaimedJob | None = None

    @property
    def current(self) -> ClaimedJob | None:
        """The job that runs now. Read by the thread that stops the worker."""
        return self._current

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

        self._current = claimed

        try:
            run_claimed_job(
                claimed,
                scratch_root=self._scratch_root,
                lease=self._lease,
                worker_stopping=self._stop,
                # A hung thread cannot be ended, and it may hold locks, such as that of the scans. So
                # the whole worker stops and Docker starts it again. Other jobs go back to the queue.
                on_stalled=self._stop.set,
            )
        finally:
            self._current = None

        return True


class Worker:
    """All slots of one worker process, plus the upkeep of the queue.

    `concurrency` says how many jobs of each resource class this process runs at the same time. Each
    has its own slots, so a long render never keeps a scan waiting.
    """

    def __init__(
        self,
        *,
        name: str,
        concurrency: Mapping[JobResource, int],
        scratch_root: Path,
        stop: threading.Event,
        lease: timedelta = LEASE,
        stop_grace: timedelta = STOP_GRACE,
        upkeep_seconds: float = UPKEEP_SECONDS,
        heartbeat_file: Path = HEARTBEAT_FILE,
    ) -> None:
        self._scratch_root = scratch_root
        self._stop = stop
        self._stop_grace = stop_grace
        self._upkeep_seconds = upkeep_seconds
        self._heartbeat_file = heartbeat_file
        self._slots = [
            WorkerLoop(
                name=f"{name}/{resource}-{number}",
                resources=[resource],
                scratch_root=scratch_root,
                lease=lease,
                stop=stop,
            )
            for resource, limit in concurrency.items()
            for number in range(1, limit + 1)
        ]

    def run(self) -> None:
        """Returns after `stop` is set and every job has ended or gone back to the queue."""
        # Daemon threads: a handler that does not react to the stop must not keep the process alive.
        threads = [threading.Thread(target=slot.run, daemon=True) for slot in self._slots]

        for thread in threads:
            thread.start()

        while not self._stop.is_set():
            queue_is_kept = self._keep_queue()

            if queue_is_kept and all(thread.is_alive() for thread in threads):
                beat(self._heartbeat_file)

            self._stop.wait(self._upkeep_seconds)

        self._wait_for(threads)
        self._hand_back_jobs()

    def _keep_queue(self) -> bool:
        """False when the database could not be reached, so the health check reports it."""
        steps: tuple[Callable[[], None], ...] = (
            _recover_lost_jobs,
            # After the step above: a job that is not run again would keep its files until a restart.
            lambda: remove_abandoned_scratch(self._scratch_root),
            enqueue_periodic_jobs,
        )
        succeeded = True

        for step in steps:
            try:
                step()
            except Exception:
                logger.exception("The upkeep of the job queue failed, trying again")
                succeeded = False

        return succeeded

    def _wait_for(self, threads: Sequence[threading.Thread]) -> None:
        give_up_at = time.monotonic() + self._stop_grace.total_seconds()

        for thread in threads:
            thread.join(max(0.0, give_up_at - time.monotonic()))

    def _hand_back_jobs(self) -> None:
        """Queues the jobs that did not stop in time. Their handlers can no longer save anything."""
        for slot in self._slots:
            claimed = slot.current

            if claimed is None:
                continue

            try:
                with session_scope() as session:
                    limit_lock_wait(session, HAND_BACK_LOCK_WAIT)
                    finish_stopped(session, claimed, "interrupted")

                logger.warning("Job %s (%s) did not stop in time, queued again", claimed.id, claimed.kind)
            except LeaseLost:
                # It ended just now.
                pass
            except Exception:
                logger.exception("Job %s could not be queued again; its lease will expire", claimed.id)


def _recover_lost_jobs() -> None:
    with session_scope() as session:
        lost = recover_lost_jobs(session)

    if lost:
        logger.warning("Took back %d job(s) from a worker that disappeared", lost)
