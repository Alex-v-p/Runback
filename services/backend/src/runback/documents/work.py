"""The background jobs of this feature: their names, input and how to queue them."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy.orm import Session

from runback.activity.service import Actor
from runback.jobs.service import enqueue
from runback.sources.models import Entry

READ_KIND = "documents.read"
RECOGNISE_KIND = "documents.recognise_text"

# Lower runs first. Recognition is slow and nothing waits for it.
RECOGNISE_PRIORITY = 500


class ReadPayload(BaseModel):
    content_id: UUID
    kind: Literal["image", "pdf"]
    # Read again although a result exists: the owner asked for another try.
    again: bool = False


class RecognisePayload(BaseModel):
    content_id: UUID
    kind: Literal["image", "pdf"]
    # 1 for an image.
    page_number: int


def queue_reading(db: Session, payload: ReadPayload, entry: Entry) -> None:
    suffix = ":again" if payload.again else ""
    enqueue(
        db,
        READ_KIND,
        payload,
        dedupe_key=f"{payload.content_id}{suffix}",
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
        dedupe_key=f"{payload.content_id}:{payload.page_number}",
        priority=RECOGNISE_PRIORITY,
        requested_by=Actor("app"),
        source_id=source_id,
        target_type="entry",
        target_id=str(entry_id),
    )
