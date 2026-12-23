"""What a feature needs to define background work: a handler, its context and its errors."""

from collections.abc import Callable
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

    def progress(self, done: float, total: float | None = None, *, unit: str, stage: str) -> None: ...

    def checkpoint(self, key: str, data: Json) -> None:
        """Remembers finished work for a later attempt. Writing the same key again replaces it."""

    def load_checkpoint(self, key: str) -> Json | None: ...

    def check_stop(self) -> None:
        """Raises `JobCancelled` or `JobPaused` on request. Call it between units of work."""


@dataclass(frozen=True)
class JobHandler:
    """`run` may be repeated after a crash: it must give the same end result when it is."""

    kind: str
    payload: type[BaseModel]
    resource: JobResource
    # The payload is an instance of `payload`; Any lets a handler name its own payload type.
    run: Callable[[JobContext, Any], Json | None]
    max_attempts: int = 3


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


class LeaseLost(Exception):
    """Another worker may own the job now, so nothing of this attempt may be saved any more."""
