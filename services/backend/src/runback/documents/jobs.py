from datetime import timedelta

from runback.documents import catch_up, processing
from runback.documents.work import (
    CATCH_UP_KIND,
    DRAW_KIND,
    READ_KIND,
    RECOGNISE_KIND,
    CatchUpPayload,
    DrawPayload,
    ReadPayload,
    RecognisePayload,
)
from runback.jobs.contracts import JobHandler, PeriodicJob

CATCH_UP_INTERVAL = timedelta(minutes=10)

HANDLERS: list[JobHandler] = [
    JobHandler(READ_KIND, ReadPayload, "cpu", processing.read_file),
    JobHandler(DRAW_KIND, DrawPayload, "cpu", processing.draw_pictures),
    JobHandler(RECOGNISE_KIND, RecognisePayload, "cpu", processing.recognise),
    JobHandler(CATCH_UP_KIND, CatchUpPayload, "cpu", catch_up.catch_up),
]

PERIODIC: list[PeriodicJob] = [
    PeriodicJob(
        CATCH_UP_KIND,
        interval=lambda db: CATCH_UP_INTERVAL,
        payloads=lambda db: {"all": CatchUpPayload()},
    ),
]
