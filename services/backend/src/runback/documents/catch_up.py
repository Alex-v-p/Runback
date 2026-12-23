"""Picks up files that could not be read earlier, once their source is back.

Only files whose reading ended without a result are looked at, and new work is queued only when the
file opens. So an offline source costs one check per file, not a failing job per file.

It also marks work that will never run: cut off with its worker, or cancelled while it was queued.
"""

from datetime import timedelta
from uuid import UUID

from sqlalchemy import ColumnElement, String, cast, exists, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import aliased

from runback.core import clock
from runback.core.db import Json
from runback.documents.models import DocumentInfo, DocumentReading, ImageInfo, TextRecognition
from runback.documents.work import (
    CANCELLED_CODE,
    READ_KIND,
    READING_CANCELLED,
    RECOGNISE_KIND,
    RECOGNITION_CANCELLED,
    CatchUpPayload,
    ReadPayload,
    RecognisePayload,
    queue_reading,
    queue_recognition,
)
from runback.jobs.contracts import JobContext
from runback.jobs.models import ACTIVE_STATES, Job
from runback.sources.contracts import ContentUnavailable, FileSourceError
from runback.sources.service import open_content

# Far longer than one file or page takes: its worker is gone.
CUT_OFF_AFTER = timedelta(minutes=30)
# The job's own quick retries come first.
WAIT_BEFORE_NEW_JOB = timedelta(minutes=5)

# Codes of `processing.unavailable`: the file itself was never judged.
UNAVAILABLE_CODES = (
    "file_offline",
    "file_denied",
    "file_unreadable",
    "file_changed",
    "file_missing",
    # Its source is switched off or removed.
    "file_unknown",
)

CUT_OFF = {
    "state": "failed",
    "error_code": "interrupted",
    "error_detail": "Reading this file stopped before it was finished.",
}


def catch_up(context: JobContext, payload: CatchUpPayload) -> Json:
    _mark_cut_off_work(context)
    _mark_cancelled_readings(context)
    _mark_cancelled_recognitions(context)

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


def _mark_cancelled_readings(context: JobContext) -> None:
    """A job cancelled while it was queued never ran, so it left no trace with the file."""
    later = aliased(Job)
    is_active = exists().where(
        later.kind == Job.kind, later.dedupe_key == Job.dedupe_key, later.state.in_(ACTIVE_STATES)
    )

    with context.db() as db:
        payloads = db.scalars(
            select(Job.payload).where(Job.kind == READ_KIND, Job.state == "cancelled", ~is_active)
        ).all()

        for saved in payloads:
            payload = ReadPayload.model_validate(saved)
            info_table = ImageInfo if payload.kind == "image" else DocumentInfo

            if db.get(info_table, payload.content_id) is not None:
                continue

            db.execute(
                insert(DocumentReading)
                .values(
                    content_id=payload.content_id,
                    kind=payload.kind,
                    state="failed",
                    error_code=CANCELLED_CODE,
                    error_detail=READING_CANCELLED,
                    updated_at=clock.now(),
                )
                .on_conflict_do_nothing()
            )


def _mark_cancelled_recognitions(context: JobContext) -> None:
    with context.db() as db:
        db.execute(
            update(TextRecognition)
            .where(
                TextRecognition.state == "pending",
                TextRecognition.started_at.is_(None),
                _has_recognition_job("cancelled"),
                ~_has_recognition_job(*ACTIVE_STATES),
            )
            .values(
                state="failed",
                error_code=CANCELLED_CODE,
                error_detail=RECOGNITION_CANCELLED,
                updated_at=clock.now(),
            )
        )


def _has_recognition_job(*states: str) -> ColumnElement[bool]:
    """Whether the page of a `TextRecognition` row has a job in one of these states."""
    # The keys `queue_recognition` makes: the row does not say which kind the file was read as.
    keys = [
        func.concat(cast(TextRecognition.content_id, String), f":{kind}:", TextRecognition.page_number)
        for kind in ("image", "pdf")
    ]

    return exists().where(Job.kind == RECOGNISE_KIND, Job.dedupe_key.in_(keys), Job.state.in_(states))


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
