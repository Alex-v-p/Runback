"""The background work of the job queue itself."""

from datetime import timedelta

from pydantic import BaseModel

from runback.core.db import Json
from runback.jobs.cleanup import remove_old_jobs
from runback.jobs.contracts import JobContext, JobHandler, PeriodicJob

CLEAN_UP_KIND = "jobs.clean_up"


class CleanUpPayload(BaseModel):
    pass


def clean_up(context: JobContext, _payload: CleanUpPayload) -> Json:
    removed = 0

    while True:
        context.check_stop()

        with context.db() as db:
            removed_now = remove_old_jobs(db)

        if removed_now == 0:
            return {"removed": removed}

        removed += removed_now


HANDLERS: list[JobHandler] = [
    JobHandler(kind=CLEAN_UP_KIND, payload=CleanUpPayload, resource="cpu", run=clean_up),
]

PERIODIC: list[PeriodicJob] = [
    PeriodicJob(
        kind=CLEAN_UP_KIND,
        interval=lambda _db: timedelta(days=1),
        payloads=lambda _db: {"jobs": CleanUpPayload()},
    ),
]
