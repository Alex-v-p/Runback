"""The worker: takes jobs from the queue and runs several at once, limited per resource class."""

import logging
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

from sqlalchemy import select

# Loads the tables of every feature before a slot starts: a job refers to tables of other features, so
# the first claim after a start would fail while another thread is still importing them.
import runback.features  # noqa: F401
from runback.core.config import JobResource
from runback.core.db import session_scope
from runback.jobs import hanging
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

# A thread that lost its job gets this long to come free, such as by stopping its tool.
TIME_TO_COME_FREE = timedelta(minutes=1)
# After this, somebody else looks whether the source answers: the thread may hang for ever.
THREAD_TELLS_FOR = timedelta(hours=6)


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
        may_take_lost: Callable[[], bool] = lambda: True,
        on_stalled: Callable[["LostSlot"], None] | None = None,
    ) -> None:
        self._name = name
        self._resources = resources
        self._scratch_root = scratch_root
        self._lease = lease
        self._stop = stop or threading.Event()
        self._may_take_lost = may_take_lost
        self._on_stalled = on_stalled
        self._current: ClaimedJob | None = None
        # Its handler hung. When that ever returns, another slot has taken the place of this one.
        self._is_lost = False

    @property
    def current(self) -> ClaimedJob | None:
        """The job that runs now. Read by the thread that stops the worker."""
        return self._current

    def stop(self) -> None:
        """Ends `run` after the current job, which goes back to the queue at its next `check_stop`."""
        self._stop.set()

    def run(self) -> None:
        while not self._stop.is_set() and not self._is_lost:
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
            claimed = claim_next(
                session,
                worker=self._name,
                resources=self._resources,
                lease=self._lease,
                take_lost=self._may_take_lost(),
            )

        if claimed is None:
            return False

        self._current = claimed

        try:
            run_claimed_job(
                claimed,
                scratch_root=self._scratch_root,
                lease=self._lease,
                worker_stopping=self._stop,
                on_stalled=lambda is_source_held: self._lose(claimed, is_source_held),
            )
        finally:
            self._current = None

        return True

    def replacement(self) -> "WorkerLoop":
        return WorkerLoop(
            name=self._name,
            resources=self._resources,
            scratch_root=self._scratch_root,
            lease=self._lease,
            stop=self._stop,
            may_take_lost=self._may_take_lost,
            on_stalled=self._on_stalled,
        )

    def _lose(self, claimed: ClaimedJob, is_source_held: bool) -> None:
        self._is_lost = True

        if self._on_stalled is not None:
            self._on_stalled(LostSlot(self, claimed, is_source_held))


@dataclass(frozen=True)
class LostSlot:
    """A slot whose thread hangs. Its job was taken from it, but a thread cannot be ended."""

    slot: WorkerLoop
    claimed: ClaimedJob
    # Its source counts as not answering, so nothing else hangs on it for now.
    is_source_held: bool
    since: float = field(default_factory=time.monotonic)

    def has_had_time(self) -> bool:
        return time.monotonic() - self.since >= TIME_TO_COME_FREE.total_seconds()

    def tells_about_its_source(self) -> bool:
        age = time.monotonic() - self.since

        return self.is_source_held and self.has_had_time() and age < THREAD_TELLS_FOR.total_seconds()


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
        self._lease = lease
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
                may_take_lost=self._may_take_lost_jobs,
                on_stalled=lambda lost: self._stalled.append(lost),
            )
            for resource, limit in concurrency.items()
            for number in range(1, limit + 1)
        ]
        self._threads: dict[WorkerLoop, threading.Thread] = {}
        # Added to by the threads that watch the handlers, emptied by the upkeep.
        self._stalled: list[LostSlot] = []
        self._hanging: list[LostSlot] = []
        # None while the database is away. It counts as reachable for long when the worker starts.
        self._reachable_since: float | None = float("-inf")

    def run(self) -> None:
        """Returns after `stop` is set and every job has ended or gone back to the queue."""
        for slot in self._slots:
            self._start(slot)

        while not self._stop.is_set():
            self._replace_stalled_slots()
            queue_is_kept = self._keep_queue()

            if queue_is_kept and all(self._threads[slot].is_alive() for slot in self._slots):
                beat(self._heartbeat_file)

            if self._must_restart():
                logger.error("Work hangs that cannot be ended, and nothing else runs: starting again")
                self._stop.set()

            self._stop.wait(self._upkeep_seconds)

        self._wait_for([self._threads[slot] for slot in self._slots])
        self._hand_back_jobs()

    def _start(self, slot: WorkerLoop) -> None:
        # Daemon: a handler that does not react to the stop must not keep the process alive.
        self._threads[slot] = threading.Thread(target=slot.run, daemon=True)
        self._threads[slot].start()

    def _replace_stalled_slots(self) -> None:
        """One hanging share must not take the place of all other work."""
        while self._stalled:
            lost = self._stalled.pop()
            self._hanging.append(lost)
            self._slots.remove(lost.slot)
            replacement = lost.slot.replacement()
            self._slots.append(replacement)
            self._start(replacement)

    def _follow_hanging_threads(self) -> None:
        """A thread that hangs is the best sign that its source does not answer yet."""
        for lost in list(self._hanging):
            is_free = not self._threads[lost.slot].is_alive()

            if lost.tells_about_its_source():
                with session_scope() as session:
                    limit_lock_wait(session, HAND_BACK_LOCK_WAIT)

                    if is_free:
                        hanging.answers_again(session, lost.claimed.id)
                    else:
                        hanging.still_hangs(session, lost.claimed.id)

            if is_free:
                self._hanging.remove(lost)
                del self._threads[lost.slot]

    def _must_restart(self) -> bool:
        """Only to get rid of a hanging thread, while there is nothing to break off.

        Not for a source that counts as not answering: it would hang again after every start.
        """
        cannot_be_freed = any(not lost.is_source_held and lost.has_had_time() for lost in self._hanging)

        return cannot_be_freed and all(slot.current is None for slot in self._slots)

    def _may_take_lost_jobs(self) -> bool:
        """After an outage, the workers that still run first get the time to renew their leases."""
        since = self._reachable_since

        return since is not None and time.monotonic() - since >= self._lease.total_seconds()

    def _keep_queue(self) -> bool:
        """False when the database could not be reached, so the health check reports it."""
        steps: tuple[Callable[[], None], ...] = (
            self._check_database,
            self._recover_lost_jobs,
            # After the step above: a job that is not run again would keep its files until a restart.
            lambda: remove_abandoned_scratch(self._scratch_root),
            enqueue_periodic_jobs,
            _wake_waiting_jobs,
            self._follow_hanging_threads,
        )
        succeeded = True

        for step in steps:
            try:
                step()
            except Exception:
                logger.exception("The upkeep of the job queue failed, trying again")
                succeeded = False

        return succeeded

    def _check_database(self) -> None:
        reachable_since = self._reachable_since
        self._reachable_since = None

        with session_scope() as session:
            session.execute(select(1))

        self._reachable_since = time.monotonic() if reachable_since is None else reachable_since

    def _recover_lost_jobs(self) -> None:
        if not self._may_take_lost_jobs():
            return

        with session_scope() as session:
            lost = recover_lost_jobs(session)

        if lost:
            logger.warning("Took back %d job(s) from a worker that disappeared", lost)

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


def _wake_waiting_jobs() -> None:
    with session_scope() as session:
        limit_lock_wait(session, HAND_BACK_LOCK_WAIT)
        hanging.wake_work_of_healthy_sources(session)
