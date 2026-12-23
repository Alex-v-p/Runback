"""Picks up files that could not be read earlier, once their source is back.

Only files whose reading ended without a result are looked at, and new work is queued only when the
file opens. So an offline source costs one check per file, not a failing job per file.
"""

from datetime import timedelta
from uuid import UUID

from sqlalchemy import select, update

from runback.core import clock
from runback.core.db import Json
from runback.documents.models import DocumentInfo, DocumentReading, TextRecognition
from runback.documents.work import (
    CatchUpPayload,
    ReadPayload,
    RecognisePayload,
    queue_reading,
    queue_recognition,
)
from runback.jobs.contracts import JobContext
from runback.sources.contracts import ContentUnavailable, FileSourceError
from runback.sources.service import open_content

# Far longer than one file or page takes: its worker is gone.
CUT_OFF_AFTER = timedelta(minutes=30)
# The job's own quick retries come first.
WAIT_BEFORE_NEW_JOB = timedelta(minutes=5)

# Codes of `processing.unavailable`: the file itself was never judged.
UNAVAILABLE_CODES = ("file_offline", "file_denied", "file_unreadable", "file_changed", "file_missing")

CUT_OFF = {
    "state": "failed",
    "error_code": "interrupted",
    "error_detail": "Reading this file stopped before it was finished.",
}


def catch_up(context: JobContext, payload: CatchUpPayload) -> Json:
    _mark_cut_off_work(context)

    waiting_since = clock.now() - WAIT_BEFORE_NEW_JOB

    with context.db() as db:
        readings = db.execute(
            select(DocumentReading.content_id, DocumentReading.kind).where(
                DocumentReading.state == "failed",
                DocumentReading.error_code.in_(UNAVAILABLE_CODES),
                DocumentReading.updated_at < waiting_since,
            )
        ).all()
        recognitions = db.scalars(
            select(TextRecognition.content_id)
            .where(
                TextRecognition.state == "failed",
                TextRecognition.error_code.in_(UNAVAILABLE_CODES),
                TextRecognition.updated_at < waiting_since,
            )
            .distinct()
        ).all()

    queued = 0

    for content_id, kind in readings:
        context.check_stop()
        queued += _read_again(context, ReadPayload(content_id=content_id, kind=kind))

    for content_id in recognitions:
        context.check_stop()
        queued += _recognise_again(context, content_id)

    return {"queued": queued}


def _mark_cut_off_work(context: JobContext) -> None:
    now = clock.now()
    values = {**CUT_OFF, "updated_at": now}

    with context.db() as db:
        db.execute(
            update(DocumentReading)
            .where(DocumentReading.state == "running", DocumentReading.updated_at < now - CUT_OFF_AFTER)
            .values(**values)
        )
        db.execute(
            update(TextRecognition)
            .where(TextRecognition.state == "pending", TextRecognition.started_at < now - CUT_OFF_AFTER)
            .values(**values, started_at=None)
        )


def _read_again(context: JobContext, payload: ReadPayload) -> int:
    with context.db() as db:
        try:
            handle = open_content(db, payload.content_id)
            handle.open().close()
        except (ContentUnavailable, FileSourceError):
            return 0

        queue_reading(db, payload, handle.entry)

    return 1


def _recognise_again(context: JobContext, content_id: UUID) -> int:
    with context.db() as db:
        try:
            handle = open_content(db, content_id)
            handle.open().close()
        except (ContentUnavailable, FileSourceError):
            return 0

        document = db.get(DocumentInfo, content_id)
        is_pdf = document is not None and document.state == "ok"
        failed = [TextRecognition.content_id == content_id, TextRecognition.state == "failed"]
        page_numbers = db.scalars(
            update(TextRecognition)
            .where(*failed, TextRecognition.error_code.in_(UNAVAILABLE_CODES))
            .values(state="pending", error_code=None, error_detail=None, updated_at=clock.now())
            .returning(TextRecognition.page_number)
        ).all()

        for page_number in page_numbers:
            queue_recognition(
                db,
                RecognisePayload(
                    content_id=content_id, kind="pdf" if is_pdf else "image", page_number=page_number
                ),
                source_id=handle.entry.source_id,
                entry_id=handle.entry.id,
            )

    return len(page_numbers)
