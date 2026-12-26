from runback.games.pairs import ALIGNMENT_JOB, AlignmentPayload, run_alignment_check
from runback.games.service import (
    REFRESH_INTERVAL,
    REFRESH_JOB,
    RefreshPayload,
    refresh_targets,
    run_refresh,
)
from runback.jobs.contracts import JobHandler, PeriodicJob

HANDLERS: list[JobHandler] = [
    JobHandler(kind=REFRESH_JOB, payload=RefreshPayload, resource="cpu", run=run_refresh),
    JobHandler(kind=ALIGNMENT_JOB, payload=AlignmentPayload, resource="media", run=run_alignment_check),
]

PERIODIC: list[PeriodicJob] = [
    PeriodicJob(kind=REFRESH_JOB, interval=lambda _db: REFRESH_INTERVAL, payloads=refresh_targets),
]
