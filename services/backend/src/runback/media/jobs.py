from datetime import timedelta

from pydantic import BaseModel

from runback.jobs.contracts import JobHandler, PeriodicJob
from runback.media import processing, service
from runback.media.service import AssetPayload, ContentPayload, FramePayload


class CleanPayload(BaseModel):
    pass


CLEAN_JOB = "media.clean_cache"

HANDLERS: list[JobHandler] = [
    JobHandler(service.CHECK_JOB, ContentPayload, "media", processing.check_video),
    JobHandler(service.FULL_CHECK_JOB, ContentPayload, "media", processing.check_everything),
    JobHandler(service.PICTURES_JOB, ContentPayload, "media", processing.make_pictures),
    JobHandler(service.PREVIEW_JOB, AssetPayload, "render", processing.make_preview),
    # Its own resource class, so the owner does not wait behind long checks.
    JobHandler(service.SAVE_FRAME_JOB, FramePayload, "cpu", processing.save_frame),
    JobHandler(CLEAN_JOB, CleanPayload, "cpu", processing.clean_cache),
]

PERIODIC: list[PeriodicJob] = [
    PeriodicJob(
        kind=CLEAN_JOB,
        interval=lambda _db: timedelta(hours=1),
        payloads=lambda _db: {"cache": CleanPayload()},
    ),
]
