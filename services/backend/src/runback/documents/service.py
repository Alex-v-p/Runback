"""Images, PDFs and other files that are not video: what is known about them and how to read them."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import BinaryIO, Literal
from uuid import UUID

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from runback.core import clock
from runback.core.errors import AppError, Conflict, NotFound
from runback.documents import store
from runback.documents.models import (
    DocumentInfo,
    DocumentPage,
    DocumentReading,
    ImageInfo,
    ReadableKind,
    TextRecognition,
    TextSource,
)
from runback.documents.recognition import recognise_text
from runback.documents.work import DRAW_KIND, DrawPayload, ReadPayload, queue_drawing, queue_reading
from runback.jobs.models import Job
from runback.sources.contracts import ContentHandle, ContentUnavailable, FileSourceError
from runback.sources.models import Content, Dataset, Entry, Source
from runback.sources.service import REASON_BY_FILE_ERROR, open_content, switched_off

__all__ = [
    "Availability",
    "UnreadableContent",
    "describe_availability",
    "find_entry",
    "find_thumbnail",
    "list_unreadable",
    "on_content_ready",
    "open_file",
    "open_original",
    "recognise_text",
    "retry_reading",
]

Availability = Literal["available", "offline", "denied", "missing", "changed", "unreadable", "unknown"]

# Read errors of a picture that may still open in the browser (rule 28): it is not "Couldn't be read".
UNPARSED_IMAGE_CODES = ("too_large", "too_slow", "stopped")

WAIT_BEFORE_DRAWING_AGAIN = timedelta(minutes=5)
LONGEST_DRAWING_PAUSE = timedelta(days=1)

UNAVAILABLE_ERRORS: dict[str, tuple[int, str]] = {
    "offline": (503, "The folder with this file is offline."),
    "denied": (403, "The app is not allowed to read this file."),
    "missing": (404, "This file is not there any more."),
    "changed": (409, "This file changed. It shows again after the next scan."),
    "unreadable": (503, "This file could not be read just now."),
    "unknown": (409, "This file is not ready yet."),
    "source_removed": (403, "You stopped using the source of this file."),
    "left_out": (403, "You left this file out."),
}


@dataclass(frozen=True)
class UnreadableContent:
    """For the check-up list. In state "unreadable" the file was never judged; the code says why."""

    content_id: UUID
    media_kind: ReadableKind
    state: str
    error_code: str | None
    error_detail: str | None


def on_content_ready(db: Session, content: Content, entry: Entry) -> None:
    """Queues reading of an image or PDF that has no result yet."""
    # The kind of this file: another file with the same bytes may have a name of another kind.
    if entry.media_kind not in ("image", "pdf"):
        return

    info_table = ImageInfo if entry.media_kind == "image" else DocumentInfo

    if db.get(info_table, content.id) is None:
        queue_reading(db, ReadPayload(content_id=content.id, kind=entry.media_kind), entry)
    else:
        draw_lost_pictures(db, entry)


def draw_lost_pictures(db: Session, entry: Entry) -> None:
    """Queues drawing when a picture that was made has no file any more.

    Work that failed or was cancelled is left alone: otherwise every look would start it again.
    """
    content_id = entry.content_id

    if content_id is None or entry.media_kind not in ("image", "pdf"):
        return

    if not store.has_lost_picture(db, content_id):
        return

    payload = DrawPayload(content_id=content_id, kind=entry.media_kind)

    if _is_drawing_held_back(db, payload):
        return

    try:
        handle = open_content(db, content_id)
    except ContentUnavailable:
        return

    queue_drawing(db, payload, handle.entry)


def _is_drawing_held_back(db: Session, payload: DrawPayload) -> bool:
    """Whether a job is on it already, was cancelled, or failed only a short while ago.

    The pause doubles with every failure, so a file that never draws is not tried at every look.
    """
    of_this_file = (Job.kind == DRAW_KIND, Job.dedupe_key == f"{payload.content_id}:{payload.kind}")
    latest = db.execute(
        select(Job.state, Job.finished_at)
        .where(*of_this_file)
        .order_by(Job.finished_at.desc().nulls_first())
    ).first()

    if latest is None or latest.state == "succeeded":
        return False

    if latest.state != "failed" or latest.finished_at is None:
        return True

    failures = db.scalar(select(func.count()).select_from(Job).where(*of_this_file, Job.state == "failed"))
    pause = min(WAIT_BEFORE_DRAWING_AGAIN * 2 ** (min(failures or 1, 10) - 1), LONGEST_DRAWING_PAUSE)

    return bool(clock.now() - latest.finished_at < pause)


def find_entry(db: Session, entry_id: UUID) -> Entry:
    # Stopgap: the sources package offers no lookup of an entry yet.
    entry = db.get(Entry, entry_id)

    if entry is None or entry.kind != "file":
        raise NotFound("This file does not exist.", code="file_not_found")

    return entry


def open_original(db: Session, entry: Entry) -> ContentHandle:
    """An available location with the entry's bytes. Raises an `AppError` that says why not."""
    if reason_off := switched_off(db, entry):
        raise _cannot_open(reason_off)

    if entry.content_id is None:
        reason: str = _entry_availability(db, entry)
        reason = "unknown" if reason == "available" else reason
    else:
        try:
            return open_content(db, entry.content_id)
        except ContentUnavailable as error:
            reason = error.reason

    raise _cannot_open(reason)


def open_file(handle: ContentHandle) -> BinaryIO:
    try:
        return handle.open()
    except FileSourceError as error:
        raise _cannot_open(REASON_BY_FILE_ERROR[error.code]) from error


def describe_availability(db: Session, entry: Entry) -> Availability:
    # The API has no word of its own for this yet; the state of the file says which it is.
    if switched_off(db, entry):
        return "denied"

    if entry.content_id is None:
        return _entry_availability(db, entry)

    try:
        # Opened as well: a file without read permission still shows its size and date.
        open_content(db, entry.content_id).open().close()
    except ContentUnavailable as error:
        return error.reason
    except FileSourceError as error:
        return REASON_BY_FILE_ERROR[error.code]

    return "available"


def retry_reading(db: Session, entry: Entry) -> None:
    """One more check of a file that was damaged or could not be read."""
    if entry.content_id is None or entry.media_kind not in ("image", "pdf"):
        raise Conflict("There is nothing to read in this file.", code="nothing_to_read")

    payload = ReadPayload(content_id=entry.content_id, kind=entry.media_kind)
    queue_reading(db, payload, entry)


def neighbour_images(db: Session, entry: Entry) -> tuple[UUID | None, UUID | None]:
    """The images before and after this one in its folder, in natural name order."""
    siblings = db.scalars(
        select(Entry.id)
        .where(
            Entry.source_id == entry.source_id,
            Entry.parent_id.is_not_distinct_from(entry.parent_id),
            Entry.media_kind == "image",
            Entry.presence == "present",
            (Entry.hidden_at.is_(None)) | (Entry.id == entry.id),
        )
        .order_by(Entry.sort_key, Entry.id)
    ).all()

    if entry.id not in siblings:
        return None, None

    position = siblings.index(entry.id)
    previous_id = siblings[position - 1] if position > 0 else None
    next_id = siblings[position + 1] if position + 1 < len(siblings) else None

    return previous_id, next_id


def get_image_info(db: Session, content_id: UUID) -> ImageInfo | None:
    return db.get(ImageInfo, content_id)


def get_document_info(db: Session, content_id: UUID) -> DocumentInfo | None:
    return db.get(DocumentInfo, content_id)


def get_failed_reading(db: Session, content_id: UUID, kind: ReadableKind) -> DocumentReading | None:
    """Why there is no result for this file. None while it waits, and once it has a result."""
    reading = db.get(DocumentReading, (content_id, kind))

    return reading if reading is not None and reading.state == "failed" else None


def get_page_texts(db: Session, content_id: UUID, page_number: int) -> dict[TextSource, str]:
    pages = db.scalars(
        select(DocumentPage).where(
            DocumentPage.content_id == content_id, DocumentPage.page_number == page_number
        )
    )

    return {page.text_source: page.text for page in pages}


def get_recognitions(db: Session, content_id: UUID) -> dict[int, TextRecognition]:
    rows = db.scalars(select(TextRecognition).where(TextRecognition.content_id == content_id))

    return {row.page_number: row for row in rows}


def count_text_pages(db: Session, content_id: UUID) -> int:
    query = select(func.count(DocumentPage.page_number.distinct()))

    return db.scalar(query.where(DocumentPage.content_id == content_id)) or 0


def is_page_unread(document: DocumentInfo, page_number: int, texts: Mapping[TextSource, str]) -> bool:
    """Whether the page was left out because the document is longer than the reading limits."""
    return not texts and page_number > (document.recognition_read_to or 0)


def count_unread_pages(db: Session, document: DocumentInfo) -> int:
    """How many pages `is_page_unread` holds for."""
    read_to = document.recognition_read_to or 0
    later_pages_with_text = db.scalar(
        select(func.count(DocumentPage.page_number.distinct())).where(
            DocumentPage.content_id == document.content_id, DocumentPage.page_number > read_to
        )
    )

    return max(0, (document.page_count or 0) - read_to) - (later_pages_with_text or 0)


def find_thumbnail(db: Session, content_id: UUID) -> Path | None:
    return store.find_picture(db, content_id, "thumbnail", store.THUMBNAIL_KEY)


def find_page_picture(db: Session, content_id: UUID, page_number: int) -> Path | None:
    return store.find_picture(db, content_id, "page_image", store.page_key(page_number))


def list_unreadable(db: Session) -> list[UnreadableContent]:
    """Images and PDFs that were tried and could not be read."""
    images = db.scalars(select(ImageInfo).where(ImageInfo.state != "ok"))
    documents = db.scalars(select(DocumentInfo).where(DocumentInfo.state != "ok"))
    has_image_result = select(ImageInfo.content_id).where(ImageInfo.content_id == DocumentReading.content_id)
    has_pdf_result = select(DocumentInfo.content_id).where(
        DocumentInfo.content_id == DocumentReading.content_id
    )
    without_result = db.scalars(
        select(DocumentReading).where(
            DocumentReading.state == "failed",
            or_(
                and_(DocumentReading.kind == "image", ~has_image_result.exists()),
                and_(DocumentReading.kind == "pdf", ~has_pdf_result.exists()),
            ),
        )
    )

    return [
        *(
            UnreadableContent(row.content_id, "image", row.state, row.error_code, row.error_detail)
            for row in images
        ),
        *(
            UnreadableContent(row.content_id, "pdf", row.state, row.error_code, row.error_detail)
            for row in documents
        ),
        *(
            UnreadableContent(row.content_id, row.kind, "unreadable", row.error_code, row.error_detail)
            for row in without_result
        ),
    ]


def _cannot_open(reason: str) -> AppError:
    status, detail = UNAVAILABLE_ERRORS[reason]

    return AppError(detail, code=f"file_{reason}", title="This file cannot be opened now", status=status)


def _entry_availability(db: Session, entry: Entry) -> Availability:
    """For a file without a content identity, from what the last scan saw."""
    healths = db.execute(
        select(Source.health, Dataset.health)
        .join(Dataset, Dataset.source_id == Source.id)
        .where(Source.id == entry.source_id, Dataset.id == entry.dataset_id)
    ).one()

    if "offline" in healths:
        return "offline"

    if "denied" in healths:
        return "denied"

    if entry.presence == "missing":
        return "missing"

    if entry.access in ("denied", "excluded"):
        return "denied"

    return "unreadable" if entry.access == "unreadable" else "available"
