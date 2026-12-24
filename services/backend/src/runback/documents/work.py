"""The background jobs of this feature: their names, input and how to queue them."""

from uuid import UUID

from pydantic import BaseModel
from sqlalchemy.orm import Session

from runback.activity.service import Actor
from runback.documents.models import ReadableKind
from runback.jobs.service import enqueue
from runback.sources.models import Entry

READ_KIND = "documents.read"
RECOGNISE_KIND = "documents.recognise_text"
CATCH_UP_KIND = "documents.catch_up"
# Only draws pictures again whose files are gone. What is known about the file stays as it is.
DRAW_KIND = "documents.draw_pictures"

# Behind reading new files: a cleared store can ask for very many drawings.
DRAW_PRIORITY = 200
# Lower runs first. Recognition is slow and nothing waits for it.
RECOGNISE_PRIORITY = 500


# What a file or page shows when the owner cancelled its job. Nothing queues it again by itself.
CANCELLED_CODE = "cancelled"
READING_CANCELLED = "Reading this file was cancelled."
RECOGNITION_CANCELLED = "Text recognition was cancelled."


class ReadPayload(BaseModel):
    content_id: UUID
    kind: ReadableKind


class RecognisePayload(BaseModel):
    content_id: UUID
    kind: ReadableKind
    # 1 for an image.
    page_number: int


class DrawPayload(BaseModel):
    content_id: UUID
    kind: ReadableKind


class CatchUpPayload(BaseModel):
    pass


def queue_reading(db: Session, payload: ReadPayload, entry: Entry) -> None:
    # The same key for every try, so that a later try settles the failure of an earlier one.
    enqueue(
        db,
        READ_KIND,
        payload,
        dedupe_key=f"{payload.content_id}:{payload.kind}",
        requested_by=Actor("app"),
        source_id=entry.source_id,
        target_type="entry",
        target_id=str(entry.id),
    )


def queue_drawing(db: Session, payload: DrawPayload, entry: Entry) -> None:
    enqueue(
        db,
        DRAW_KIND,
        payload,
        dedupe_key=f"{payload.content_id}:{payload.kind}",
        priority=DRAW_PRIORITY,
        requested_by=Actor("app"),
        source_id=entry.source_id,
        target_type="entry",
        target_id=str(entry.id),
    )


def queue_recognition(db: Session, payload: RecognisePayload, *, source_id: UUID, entry_id: UUID) -> None:
    enqueue(
        db,
        RECOGNISE_KIND,
        payload,
        dedupe_key=f"{payload.content_id}:{payload.kind}:{payload.page_number}",
        priority=RECOGNISE_PRIORITY,
        requested_by=Actor("app"),
        source_id=source_id,
        target_type="entry",
        target_id=str(entry_id),
    )
