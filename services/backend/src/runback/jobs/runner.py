"""Runs one claimed job: its context, its lease renewal and the way it ends."""

import logging
import shutil
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from pydantic import ValidationError
from pydantic_core import to_jsonable_python
from sqlalchemy import event, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as NoFreeConnection
from sqlalchemy.orm import Session

from runback.core import clock
from runback.core.browser import acting_in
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

# The job's row is only locked for long by a handler that waits for itself: see `service.enqueue`.
LONGEST_LOCK_WAIT = timedelta(seconds=30)
SAVE_AGAIN_SECONDS = 1.0
DEFAULT_LEASE = timedelta(seconds=60)
# Before work runs again that the database broke off.
AFTER_OUTAGE_DELAY = timedelta(seconds=10)

# A handler that gives no sign of life for this long hangs, such as on a share that never answers.
STALLED_AFTER = timedelta(minutes=15)
STALLED_DETAIL = "The work stopped answering. A folder may be hanging."
RETRY_AFTER_STALL = timedelta(hours=1)

# PostgreSQL's codes for a server that shuts down, crashed or does not take connections yet.
SERVER_GOING_AWAY = ("57P01", "57P02", "57P03")

# These say nothing about what is being saved, so the same save may work a moment later.
DATABASE_UNAVAILABLE = (OperationalError, InterfaceError, NoFreeConnection)


class LeasedJobContext:
    """The `JobContext` of a claimed job. Every write is refused once the lease is lost."""

    def __init__(
        self,
        claimed: ClaimedJob,
        scratch_dir: Path,
        worker_stopping: threading.Event | None = None,
        lease: timedelta = DEFAULT_LEASE,
    ) -> None:
        self._claimed = claimed
        self._lease = lease
        self._away_since: float | None = None
        # When the handler last asked anything of the job.
        self.last_sign = time.monotonic()
        self._scratch_dir = scratch_dir
        self._worker_stopping = worker_stopping or threading.Event()
        self._reported: tuple[str, str, float] | None = None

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
        self.last_sign = time.monotonic()

        with new_session() as session:
            event.listen(session, "before_commit", self._fence)

            with session.begin():
                yield session

    def progress(self, done: float, total: float | None = None, *, unit: str, stage: str) -> None:
        if self._reported is not None and self._reported[:2] == (stage, unit):
            done = max(done, self._reported[2])

        self._reported = (stage, unit, done)

        def save() -> None:
            with session_scope() as session:
                limit_lock_wait(session, LONGEST_LOCK_WAIT)
                job = leases.lock_owned(session, self._claimed)
                job.progress_done = done
                job.progress_total = total
                job.progress_unit = unit
                job.stage = stage

        self._unless_database_is_away(save)

    def checkpoint(self, key: str, data: Json) -> None:
        values = {"data": data, "created_at": clock.now()}

        def save() -> None:
            with self.db() as session:
                limit_lock_wait(session, LONGEST_LOCK_WAIT)
                session.execute(
                    insert(JobCheckpoint)
                    .values(job_id=self.job_id, key=key, **values)
                    .on_conflict_do_update(
                        index_elements=[JobCheckpoint.job_id, JobCheckpoint.key], set_=values
                    )
                )

        self._once_database_is_back(save)

    def load_checkpoint(self, key: str) -> Json | None:
        def load() -> Json | None:
            with session_scope() as session:
                saved = session.get(JobCheckpoint, (self.job_id, key))

                return saved.data if saved else None

        return self._once_database_is_back(load)

    def check_stop(self) -> None:
        def look() -> None:
            with session_scope() as session:
                limit_lock_wait(session, LONGEST_LOCK_WAIT)
                job = leases.lock_owned(session, self._claimed)

                if job.cancel_requested_at is not None:
                    raise JobCancelled

                if job.pause_requested_at is not None:
                    raise JobPaused

        self._unless_database_is_away(look)

        if self._worker_stopping.is_set():
            raise JobInterrupted

    def _unless_database_is_away(self, action: Callable[[], None]) -> None:
        """Skips this round while the database is away: the work goes on, for up to one lease."""
        self.last_sign = time.monotonic()

        try:
            action()
        except DATABASE_UNAVAILABLE as error:
            if not is_database_away(error):
                raise

            self._away_since = self._away_since or time.monotonic()

            if time.monotonic() - self._away_since >= self._lease.total_seconds():
                raise

            logger.warning("Job %s: the database is away, going on", self.job_id)
        else:
            self._away_since = None

    def _once_database_is_back[Result](self, action: Callable[[], Result]) -> Result:
        """For what the work cannot go on without, such as a checkpoint."""
        self.last_sign = time.monotonic()
        give_up_at = time.monotonic() + self._lease.total_seconds()

        while True:
            try:
                return action()
            except DATABASE_UNAVAILABLE as error:
                if not is_database_away(error) or time.monotonic() >= give_up_at:
                    raise

                logger.warning("Job %s: waiting for the database", self.job_id)

                if self._worker_stopping.wait(SAVE_AGAIN_SECONDS):
                    raise JobInterrupted from error

    def _fence(self, session: Session) -> None:
        # Savepoints also fire this event. Locking the job that early would block the job's own
        # progress reports until the outer transaction ends, so only the real commit is fenced.
        if not session.in_nested_transaction():
            leases.lock_owned(session, self._claimed)


def is_database_away(error: Exception) -> bool:
    """Whether the database could not be reached, and not that it refused what was asked."""
    if isinstance(error, NoFreeConnection | InterfaceError):
        return True

    if not isinstance(error, DBAPIError):
        return False

    # A connection that could not be made at all has no code.
    code = getattr(error.orig, "sqlstate", None)

    return error.connection_invalidated or code is None or code.startswith("08") or code in SERVER_GOING_AWAY


def limit_lock_wait(session: Session, longest: timedelta) -> None:
    """Makes the rest of this transaction fail when it waits longer than this for one lock."""
    milliseconds = round(longest.total_seconds() * 1000)
    session.execute(select(func.set_config("lock_timeout", f"{milliseconds}ms", True)))


def run_claimed_job(
    claimed: ClaimedJob,
    *,
    scratch_root: Path,
    lease: timedelta,
    worker_stopping: threading.Event | None = None,
    on_stalled: Callable[[], None] | None = None,
) -> None:
    """Runs the job and saves how it ended. Only a database failure is raised.

    `on_stalled` is called when the handler hangs. The job has then been taken from it already.
    """
    signs: list[LeasedJobContext] = []

    with correlation(claimed.correlation_id), acting_in(claimed.browser):
        try:
            with _keep_lease(claimed, lease, signs, on_stalled):
                _run_and_finish(claimed, scratch_root, lease, worker_stopping, signs)
        except LeaseLost:
            logger.warning("Job %s (%s): another worker took over", claimed.id, claimed.kind)


def _run_and_finish(
    claimed: ClaimedJob,
    scratch_root: Path,
    lease: timedelta,
    worker_stopping: threading.Event | None,
    signs: list[LeasedJobContext],
) -> None:
    try:
        _run_and_save(claimed, scratch_root, lease, worker_stopping, signs)
    except (LeaseLost, *DATABASE_UNAVAILABLE):
        raise
    except Exception:
        # The database refuses what the handler returned. Running it again would give the same.
        logger.exception("Job %s (%s): could not save how it ended", claimed.id, claimed.kind)
        not_saved = PermanentJobError(
            "result_not_saved", "The work ended, but its result could not be saved. The log has the details."
        )
        _finish_failed(claimed, not_saved, lease)


def _run_and_save(
    claimed: ClaimedJob,
    scratch_root: Path,
    lease: timedelta,
    worker_stopping: threading.Event | None,
    signs: list[LeasedJobContext],
) -> None:
    try:
        result = _run_handler(claimed, scratch_root, lease, worker_stopping, signs)
    except LeaseLost:
        raise
    except JobCancelled:
        _save_end(lambda session: leases.finish_cancelled(session, claimed), lease)
    except JobPaused:
        _save_end(lambda session: leases.finish_stopped(session, claimed, "paused"), lease)
    except JobInterrupted:
        _save_end(lambda session: leases.finish_stopped(session, claimed, "interrupted"), lease)
    except JobError as error:
        _finish_failed(claimed, error, lease)
    except DATABASE_UNAVAILABLE as error:
        if not is_database_away(error):
            _finish_unexpected(claimed, lease)
            return

        # Not the work's fault, so it uses up no try.
        logger.warning("Job %s (%s): the database went away, queued again", claimed.id, claimed.kind)
        _save_end(
            lambda session: leases.finish_stopped(session, claimed, "interrupted", delay=AFTER_OUTAGE_DELAY),
            lease,
        )
    except (Exception, SystemExit):
        # SystemExit too: a library that calls sys.exit() must not take the worker along.
        _finish_unexpected(claimed, lease)
    else:
        storable = None if result is None else to_jsonable_python(_without_unstorable_text(result))
        _save_end(lambda session: leases.finish_succeeded(session, claimed, storable), lease)


def _finish_unexpected(claimed: ClaimedJob, lease: timedelta) -> None:
    """Call it while the error is being handled, so the log gets its traceback."""
    # The owner sees this text; the traceback stays in the log.
    logger.exception("Job %s (%s) failed unexpectedly", claimed.id, claimed.kind)
    unexpected = RetryableJobError(
        "unexpected_error", "Something unexpected went wrong. The log has the details."
    )
    _finish_failed(claimed, unexpected, lease)


def _without_unstorable_text(value: Any) -> Any:
    """Replaces what PostgreSQL refuses in text: NUL, and the surrogates of a name that is not UTF-8."""
    if isinstance(value, str):
        return value.encode("utf-8", "replace").decode("utf-8").replace("\0", "")

    if isinstance(value, dict):
        return {_without_unstorable_text(key): _without_unstorable_text(item) for key, item in value.items()}

    if isinstance(value, list | tuple):
        return [_without_unstorable_text(item) for item in value]

    return value


def _save_end(save: Callable[[Session], None], lease: timedelta) -> None:
    """Saves how the attempt ended, also when the database is just restarting.

    Otherwise hours of finished work would run again. When an earlier try did reach the database, the
    next one raises `LeaseLost`, which changes nothing.
    """
    give_up_at = time.monotonic() + lease.total_seconds()

    while True:
        try:
            with session_scope() as session:
                save(session)

            return
        except DATABASE_UNAVAILABLE:
            if time.monotonic() >= give_up_at:
                raise

            logger.warning("Could not save how a job ended, trying again")
            time.sleep(SAVE_AGAIN_SECONDS)


def _run_handler(
    claimed: ClaimedJob,
    scratch_root: Path,
    lease: timedelta,
    worker_stopping: threading.Event | None,
    signs: list[LeasedJobContext],
) -> Json | None:
    handler = find_handler(claimed.kind)

    if handler is None:
        raise PermanentJobError("unknown_job_kind", "This version of the app cannot run this kind of job.")

    try:
        payload = handler.payload.model_validate(claimed.payload)
    except ValidationError as error:
        raise PermanentJobError("invalid_payload", "The job was saved with unusable input.") from error

    with _scratch_folder(scratch_root, claimed) as scratch_dir:
        context = LeasedJobContext(claimed, scratch_dir, worker_stopping, lease)
        signs.append(context)

        return handler.run(context, payload)


def _finish_failed(claimed: ClaimedJob, error: JobError, lease: timedelta) -> None:
    retry_after = error.retry_after if isinstance(error, RetryableJobError) else None

    def save(session: Session) -> None:
        leases.finish_failed(
            session,
            claimed,
            code=_without_unstorable_text(error.code),
            detail=_without_unstorable_text(error.detail),
            retryable=isinstance(error, RetryableJobError),
            retry_after=retry_after,
        )

    _save_end(save, lease)


@contextmanager
def _keep_lease(
    claimed: ClaimedJob,
    lease: timedelta,
    signs: list[LeasedJobContext],
    on_stalled: Callable[[], None] | None,
) -> Iterator[None]:
    """Renews the lease in the background, so a handler may take longer than one lease.

    It also watches `signs`, the context of the handler: one that hangs loses its job.
    """
    stopped = threading.Event()

    def renew_until_stopped() -> None:
        wait_seconds = lease.total_seconds() / 3

        while not stopped.wait(wait_seconds):
            wait_seconds = lease.total_seconds() / 3

            try:
                if signs and time.monotonic() - signs[0].last_sign >= STALLED_AFTER.total_seconds():
                    _give_up_on_stalled(claimed)

                    if on_stalled is not None:
                        on_stalled()

                    return

                with session_scope() as session:
                    leases.renew(session, claimed, lease)
            except LeaseLost:
                return
            except Exception:
                logger.exception("Job %s: could not renew the lease, trying again", claimed.id)
                # Soon: a lease that runs out lets another worker take the job from this one.
                wait_seconds = min(wait_seconds, SAVE_AGAIN_SECONDS)

    renewal = threading.Thread(target=renew_until_stopped, name=f"lease-{claimed.id}", daemon=True)
    renewal.start()

    try:
        yield
    finally:
        stopped.set()
        renewal.join()


def _give_up_on_stalled(claimed: ClaimedJob) -> None:
    """Ends the attempt as failed. Whatever the handler still tries to save is refused."""
    logger.error("Job %s (%s) gives no sign of life", claimed.id, claimed.kind)

    with session_scope() as session:
        limit_lock_wait(session, LONGEST_LOCK_WAIT)
        leases.finish_failed(
            session,
            claimed,
            code="stalled",
            detail=STALLED_DETAIL,
            retryable=True,
            retry_after=RETRY_AFTER_STALL,
        )


@contextmanager
def _scratch_folder(scratch_root: Path, claimed: ClaimedJob) -> Iterator[Path]:
    try:
        folder = _make_scratch_folder(scratch_root, claimed)
    except OSError as error:
        logger.exception("Job %s (%s): could not make its scratch folder", claimed.id, claimed.kind)
        raise RetryableJobError(
            "scratch_unavailable",
            "The app's own folder for temporary files cannot be used. It may be full or read-only.",
        ) from error

    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _make_scratch_folder(scratch_root: Path, claimed: ClaimedJob) -> Path:
    scratch_root.mkdir(parents=True, exist_ok=True)

    # An earlier attempt whose worker was killed could not clean up. Its lease is gone, so nothing of
    # it can be saved any more.
    for leftover in scratch_root.glob(f"{claimed.id}_*"):
        shutil.rmtree(leftover, ignore_errors=True)

    folder = scratch_root / f"{claimed.id}_{claimed.lease_token}"
    folder.mkdir()

    return folder


def remove_abandoned_scratch(scratch_root: Path) -> None:
    """Removes the scratch folders of killed workers. Those of attempts that still run are kept."""
    if not scratch_root.is_dir():
        return

    # Listed before the leases are read: a claim is committed before its folder is made, so a folder
    # that another worker makes meanwhile is either not listed or has its lease in the database.
    folders = {
        folder: token for folder in scratch_root.iterdir() if (token := _lease_token_of(folder)) is not None
    }

    if not folders:
        return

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
    """None for a folder that was not made by `_make_scratch_folder`."""
    job_id, separator, token = folder.name.partition("_")

    if not separator or len(job_id) != UUID_LENGTH or len(token) != UUID_LENGTH:
        return None

    try:
        return UUID(token)
    except ValueError:
        return None
