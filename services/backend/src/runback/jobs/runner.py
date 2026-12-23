"""Runs one claimed job: its context, its lease renewal and the way it ends."""

import logging
import shutil
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import event, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from runback.core import clock
from runback.core.correlation import correlation
from runback.core.db import Json, new_session, session_scope
from runback.jobs import leases
from runback.jobs.contracts import (
    JobCancelled,
    JobError,
    JobInterrupted,
    JobPaused,
    LeaseLost,
    PermanentJobError,
    RetryableJobError,
)
from runback.jobs.leases import ClaimedJob
from runback.jobs.models import Job, JobCheckpoint
from runback.jobs.registry import find_handler

logger = logging.getLogger(__name__)

UUID_LENGTH = 36


class LeasedJobContext:
    """The `JobContext` of a claimed job. Every write is refused once the lease is lost."""

    def __init__(
        self, claimed: ClaimedJob, scratch_dir: Path, worker_stopping: threading.Event | None = None
    ) -> None:
        self._claimed = claimed
        self._scratch_dir = scratch_dir
        self._worker_stopping = worker_stopping or threading.Event()

    @property
    def job_id(self) -> UUID:
        return self._claimed.id

    @property
    def correlation_id(self) -> UUID | None:
        return self._claimed.correlation_id

    @property
    def scratch_dir(self) -> Path:
        return self._scratch_dir

    @contextmanager
    def db(self) -> Iterator[Session]:
        with new_session() as session:
            event.listen(session, "before_commit", self._fence)

            with session.begin():
                yield session

    def progress(self, done: float, total: float | None = None, *, unit: str, stage: str) -> None:
        with session_scope() as session:
            job = leases.lock_owned(session, self._claimed)
            job.progress_done = done
            job.progress_total = total
            job.progress_unit = unit
            job.stage = stage

    def checkpoint(self, key: str, data: Json) -> None:
        values = {"data": data, "created_at": clock.now()}

        with self.db() as session:
            session.execute(
                insert(JobCheckpoint)
                .values(job_id=self.job_id, key=key, **values)
                .on_conflict_do_update(index_elements=[JobCheckpoint.job_id, JobCheckpoint.key], set_=values)
            )

    def load_checkpoint(self, key: str) -> Json | None:
        with session_scope() as session:
            saved = session.get(JobCheckpoint, (self.job_id, key))

            return saved.data if saved else None

    def check_stop(self) -> None:
        with session_scope() as session:
            job = leases.lock_owned(session, self._claimed)

            if job.cancel_requested_at is not None:
                raise JobCancelled

            if job.pause_requested_at is not None:
                raise JobPaused

        if self._worker_stopping.is_set():
            raise JobInterrupted

    def _fence(self, session: Session) -> None:
        # Savepoints also fire this event. Locking the job that early would block the job's own
        # progress reports until the outer transaction ends, so only the real commit is fenced.
        if not session.in_nested_transaction():
            leases.lock_owned(session, self._claimed)


def run_claimed_job(
    claimed: ClaimedJob,
    *,
    scratch_root: Path,
    lease: timedelta,
    worker_stopping: threading.Event | None = None,
) -> None:
    """Runs the job and saves how it ended. Only a database failure is raised."""
    with correlation(claimed.correlation_id), _scratch_folder(scratch_root, claimed) as scratch_dir:
        context = LeasedJobContext(claimed, scratch_dir, worker_stopping)

        try:
            with _keep_lease(claimed, lease):
                _run_and_finish(claimed, context)
        except LeaseLost:
            logger.warning("Job %s (%s): another worker took over", claimed.id, claimed.kind)


def _run_and_finish(claimed: ClaimedJob, context: LeasedJobContext) -> None:
    try:
        result = _run_handler(claimed, context)
    except LeaseLost:
        raise
    except JobCancelled:
        with session_scope() as session:
            leases.finish_cancelled(session, claimed)
    except JobPaused:
        with session_scope() as session:
            leases.finish_stopped(session, claimed, "paused")
    except JobInterrupted:
        with session_scope() as session:
            leases.finish_stopped(session, claimed, "interrupted")
    except RetryableJobError as error:
        _finish_failed(claimed, error, retryable=True, retry_after=error.retry_after)
    except PermanentJobError as error:
        _finish_failed(claimed, error, retryable=False)
    except Exception:
        # The owner sees this text; the traceback stays in the log.
        logger.exception("Job %s (%s) failed unexpectedly", claimed.id, claimed.kind)
        unexpected = JobError("unexpected_error", "Something unexpected went wrong. The log has the details.")
        _finish_failed(claimed, unexpected, retryable=True)
    else:
        with session_scope() as session:
            leases.finish_succeeded(session, claimed, result)


def _run_handler(claimed: ClaimedJob, context: LeasedJobContext) -> Json | None:
    handler = find_handler(claimed.kind)

    if handler is None:
        raise PermanentJobError("unknown_job_kind", "This version of the app cannot run this kind of job.")

    try:
        payload = handler.payload.model_validate(claimed.payload)
    except ValidationError as error:
        raise PermanentJobError("invalid_payload", "The job was saved with unusable input.") from error

    return handler.run(context, payload)


def _finish_failed(
    claimed: ClaimedJob, error: JobError, *, retryable: bool, retry_after: timedelta | None = None
) -> None:
    with session_scope() as session:
        leases.finish_failed(
            session,
            claimed,
            code=error.code,
            detail=error.detail,
            retryable=retryable,
            retry_after=retry_after,
        )


@contextmanager
def _keep_lease(claimed: ClaimedJob, lease: timedelta) -> Iterator[None]:
    """Renews the lease in the background, so a handler may take longer than one lease."""
    stopped = threading.Event()

    def renew_until_stopped() -> None:
        while not stopped.wait(lease.total_seconds() / 3):
            try:
                with session_scope() as session:
                    leases.renew(session, claimed, lease)
            except LeaseLost:
                return
            except Exception:
                logger.exception("Job %s: could not renew the lease, trying again", claimed.id)

    renewal = threading.Thread(target=renew_until_stopped, name=f"lease-{claimed.id}", daemon=True)
    renewal.start()

    try:
        yield
    finally:
        stopped.set()
        renewal.join()


@contextmanager
def _scratch_folder(scratch_root: Path, claimed: ClaimedJob) -> Iterator[Path]:
    scratch_root.mkdir(parents=True, exist_ok=True)

    # An earlier attempt whose worker was killed could not clean up. Its lease is gone, so nothing of
    # it can be saved any more.
    for leftover in scratch_root.glob(f"{claimed.id}_*"):
        shutil.rmtree(leftover, ignore_errors=True)

    folder = scratch_root / f"{claimed.id}_{claimed.lease_token}"
    folder.mkdir()

    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def remove_abandoned_scratch(scratch_root: Path) -> None:
    """Removes the scratch folders of killed workers. Those of attempts that still run are kept."""
    if not scratch_root.is_dir():
        return

    # Listed before the leases are read: a claim is committed before its folder is made, so a folder
    # that another worker makes meanwhile is either not listed or has its lease in the database.
    folders = {
        folder: token for folder in scratch_root.iterdir() if (token := _lease_token_of(folder)) is not None
    }

    with session_scope() as session:
        held = set(
            session.scalars(
                select(Job.lease_token).where(Job.state == "running", Job.lease_token.in_(folders.values()))
            )
        )

    for folder, token in folders.items():
        if token not in held:
            shutil.rmtree(folder, ignore_errors=True)


def _lease_token_of(folder: Path) -> UUID | None:
    """None for a folder that was not made by `_scratch_folder`."""
    job_id, separator, token = folder.name.partition("_")

    if not separator or len(job_id) != UUID_LENGTH or len(token) != UUID_LENGTH:
        return None

    try:
        return UUID(token)
    except ValueError:
        return None
