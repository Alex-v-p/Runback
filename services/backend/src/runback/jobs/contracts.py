"""What a feature needs to define background work: a handler, its context and its errors."""

from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy.orm import Session

from runback.core.config import JobResource
from runback.core.db import Json


class JobContext(Protocol):
    """What a running handler may do. Any method may raise `LeaseLost`: let it pass."""

    @property
    def job_id(self) -> UUID: ...

    @property
    def correlation_id(self) -> UUID | None: ...

    @property
    def scratch_dir(self) -> Path:
        """Private to this attempt and removed afterwards. Promote finished files out of it."""

    def db(self) -> AbstractContextManager[Session]:
        """One transaction. The commit fails with `LeaseLost` when another worker took over."""

    def progress(self, done: float, total: float | None = None, *, unit: str, stage: str) -> None:
        """Counts something the owner understands, such as files. Never goes back within a stage."""

    def checkpoint(self, key: str, data: Json) -> None:
        """Remembers finished work for a later attempt. Writing the same key again replaces it."""

    def load_checkpoint(self, key: str) -> Json | None: ...

    def check_stop(self) -> None:
        """Ends the attempt when the owner cancels or pauses the job, or when the worker shuts down.

        Call it between units of work and let the exception pass: `JobCancelled`, `JobPaused` or
        `JobInterrupted`. A handler that does not call it for 30 s loses its work at a restart.
        """


@dataclass(frozen=True)
class JobHandler:
    """`run` may be repeated after a crash: it must give the same end result when it is."""

    kind: str
    payload: type[BaseModel]
    resource: JobResource
    # The payload is an instance of `payload`; Any lets a handler name its own payload type.
    run: Callable[[JobContext, Any], Json | None]
    max_attempts: int = 3
    # Jobs with the same key never run at the same time, whatever their kinds; the later one waits.
    # Such as `lambda work: f"dataset:{work.dataset_id}"`. Without it, only a kind that is also listed
    # in `PERIODIC` is kept from running twice at once on one target (see `service.enqueue`).
    exclusive: Callable[[Any], str] | None = None


@dataclass(frozen=True)
class PeriodicJob:
    """Work the app starts by itself. A package lists its own in `PERIODIC` in its `jobs.py`.

    The workers start one job per target and time slot, however many workers there are and however
    fast it finishes. Slots that passed while no worker ran are not made up for.
    """

    kind: str
    # Read again for every slot, so the owner can change it. None: switched off.
    interval: Callable[[Session], timedelta | None]
    # The payload per target. The key is stable, such as a dataset id, and part of the dedupe key.
    # A later run settles the failure of an earlier one only when their payloads are equal, so keep out
    # what differs per run, such as who asked for it.
    payloads: Callable[[Session], Mapping[str, BaseModel]]
    # What the keys are ids of, such as "dataset". The jobs then carry the key as their target.
    target_type: str | None = None
    # The source a key belongs to, so the job is counted among the work of that source.
    source_of: Callable[[Session, str], UUID | None] | None = None


class JobError(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")

        self.code = code
        self.detail = detail


class RetryableJobError(JobError):
    """May work later, such as an offline source or a busy service."""

    def __init__(self, code: str, detail: str, retry_after: timedelta | None = None) -> None:
        super().__init__(code, detail)

        self.retry_after = retry_after


class PermanentJobError(JobError):
    """Trying again cannot help, such as a damaged file."""


class JobCancelled(Exception):
    pass


class JobPaused(Exception):
    pass


class JobInterrupted(Exception):
    """The worker is shutting down. The job goes back to the queue without using up an attempt."""


class LeaseLost(Exception):
    """Another worker may own the job now, so nothing of this attempt may be saved any more."""
