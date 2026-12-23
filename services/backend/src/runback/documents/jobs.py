from runback.documents import processing
from runback.documents.work import READ_KIND, RECOGNISE_KIND, ReadPayload, RecognisePayload
from runback.jobs.contracts import JobHandler, PeriodicJob

HANDLERS: list[JobHandler] = [
    JobHandler(READ_KIND, ReadPayload, "cpu", processing.read_file),
    JobHandler(RECOGNISE_KIND, RecognisePayload, "cpu", processing.recognise),
]

PERIODIC: list[PeriodicJob] = []
