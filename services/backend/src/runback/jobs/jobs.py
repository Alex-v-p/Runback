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
    with context.db() as db:
        return {"removed": remove_old_jobs(db)}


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
