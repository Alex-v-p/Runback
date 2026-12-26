"""What the two jobs do. Both give the same end result when they are repeated."""

from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from PIL import Image
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from runback.core import clock
from runback.core.db import Json
from runback.core.ids import new_id
from runback.documents import pdfs, pictures, recognition, store
from runback.documents.detect import HEADER_BYTES, detect_type
from runback.documents.local_copy import copy_to_scratch, open_for_job, require_unchanged
from runback.documents.models import (
    DocumentInfo,
    DocumentPage,
    DocumentReading,
    ImageInfo,
    TextRecognition,
    TextSource,
)
from runback.documents.picture_process import read_picture
from runback.documents.tools import ToolFailed, ToolMissing, ToolStopped, ToolTimedOut, Warnings
from runback.documents.work import (
    CANCELLED_CODE,
    READING_CANCELLED,
    RECOGNITION_CANCELLED,
    DrawPayload,
    ReadPayload,
    RecognisePayload,
    queue_recognition,
)
from runback.jobs.contracts import (
    JobCancelled,
    JobContext,
    JobError,
    JobInterrupted,
    JobPaused,
    LeaseLost,
    PermanentJobError,
    RetryableJobError,
)
from runback.sources.contracts import ContentHandle

# Pages beyond it get no picture and are not sent to recognition.
MAX_RENDERED_PAGES = 500
MAX_REMEMBERED_WARNINGS = 50
# Longest side in pixels of a stored page picture, and of the sharper one made for recognition.
PAGE_PICTURE_SIDE = 1600
RECOGNITION_SIDE = 2400

READER_ERRORS = (ToolFailed, ToolStopped, ToolTimedOut)
# Cancelling is handled apart: that work does not come back by itself.
STOPPED_BY_REQUEST = (JobPaused, JobInterrupted)

# A busy computer can cause these too, so they never replace a result that was good.
MAY_PASS_CODES = ("stopped", "too_slow", "text_failed")

UNEXPECTED_CODE = "unexpected_error"
UNEXPECTED_DETAIL = "Something unexpected went wrong while reading this file."


def read_file(context: JobContext, payload: ReadPayload) -> Json:
    with _recorded_reading(context, payload):
        if payload.kind == "image":
            return _read_image(context, payload)

        return _read_pdf(context, payload)


def draw_pictures(context: JobContext, payload: DrawPayload) -> Json:
    """Draws the pictures of a file that was read before and whose picture files are gone."""
    handle = open_for_job(context, payload.content_id)
    copy = copy_to_scratch(context, handle)

    try:
        if payload.kind == "image":
            _draw_thumbnail(context, payload.content_id, copy)
        else:
            facts = pdfs.read_facts(copy, context.scratch_dir)

            if not _render_pages(context, payload.content_id, copy, facts.page_count):
                detail = "Some pictures could not be drawn again."
                raise RetryableJobError("drawing_unfinished", detail)
    except (pictures.BrokenImage, pdfs.UnreadablePdf) as error:
        kind = RetryableJobError if error.code in MAY_PASS_CODES else PermanentJobError
        raise kind(error.code, error.detail) from error
    except ToolMissing as error:
        detail = "The reader of this kind of file is not installed."
        raise PermanentJobError("not_installed", detail) from error

    return {"drawn": True}


def _draw_thumbnail(context: JobContext, content_id: UUID, copy: Path) -> None:
    _facts, small_copy = read_picture(copy, max_side=pictures.THUMBNAIL_SIZE, workdir=context.scratch_dir)

    with context.db() as db, Image.open(small_copy, formats=("PNG",)) as thumbnail:
        store.save_picture(db, content_id, "thumbnail", store.THUMBNAIL_KEY, thumbnail)


def recognise(context: JobContext, payload: RecognisePayload) -> Json:
    if not _start_recognition(context, payload):
        return {"state": "already done"}

    try:
        text = _recognise_page(context, payload)
    except LeaseLost:
        raise
    except JobCancelled:
        _fail_recognition(context, payload, CANCELLED_CODE, RECOGNITION_CANCELLED)
        raise
    except STOPPED_BY_REQUEST:
        with context.db() as db:
            _set_recognition(db, payload.content_id, payload.page_number, "pending")
        raise
    except JobError as error:
        _fail_recognition(context, payload, error.code, error.detail)
        raise
    except Exception:
        _fail_recognition(context, payload, UNEXPECTED_CODE, UNEXPECTED_DETAIL)
        raise

    with context.db() as db:
        _store_recognised_text(db, payload, text)

    return {"state": "found" if text else "nothing"}


def _recognise_page(context: JobContext, payload: RecognisePayload) -> str:
    handle = open_for_job(context, payload.content_id)

    try:
        if payload.kind == "image":
            picture = copy_to_scratch(context, handle)
        else:
            drawn = _draw_page_from_source(context, handle, payload.content_id, payload.page_number)

            if drawn is not None:
                text = recognition.recognise_text(drawn.picture, workdir=context.scratch_dir)

                # A failed read can sound like a known complaint. An empty page is never looked at
                # again, so with warnings only a complete copy may say so.
                if text or not drawn.had_warnings:
                    return text

            picture = _draw_page_from_copy(context, handle, payload.content_id, payload.page_number)

        return recognition.recognise_text(picture, workdir=context.scratch_dir)
    except ToolMissing as error:
        raise PermanentJobError("not_installed", "Text recognition is not installed.") from error
    except (*READER_ERRORS, pictures.BrokenImage) as error:
        detail = "The text in this picture could not be recognised."
        raise PermanentJobError("recognition_failed", detail) from error


@dataclass(frozen=True)
class DrawnPage:
    picture: Path
    had_warnings: bool


def _draw_page_from_source(
    context: JobContext, handle: ContentHandle, content_id: UUID, page_number: int
) -> DrawnPage | None:
    """Copying a large scan once per page would flood the network, so this is tried first.

    None when it may be incomplete: a new complaint may come from the connection.
    """
    with context.db() as db:
        document = db.get(DocumentInfo, content_id)
        known = set(document.reader_warnings or []) if document else set()

    had_warnings = False

    def are_known(warnings: Warnings) -> bool:
        nonlocal had_warnings
        had_warnings = bool(warnings.lines)

        return warnings.is_complete and all(pdfs.warning_kind(line) in known for line in warnings.lines)

    with suppress(*READER_ERRORS):
        picture = pdfs.render_page(
            handle.local_path(),
            page_number,
            longest_side=RECOGNITION_SIDE,
            workdir=context.scratch_dir,
            accept_warnings=are_known,
        )
        require_unchanged(handle)

        return DrawnPage(picture, had_warnings)

    return None


def _draw_page_from_copy(
    context: JobContext, handle: ContentHandle, content_id: UUID, page_number: int
) -> Path:
    printed: set[str] = set()

    def note(warnings: Warnings) -> bool:
        printed.update(pdfs.warning_kind(line) for line in warnings.lines)

        return True

    picture = pdfs.render_page(
        copy_to_scratch(context, handle),
        page_number,
        longest_side=RECOGNITION_SIDE,
        workdir=context.scratch_dir,
        accept_warnings=note,
    )
    _remember_warnings(context, content_id, printed)

    return picture


def _remember_warnings(context: JobContext, content_id: UUID, printed: set[str]) -> None:
    """Warnings the complete copy gave are about the file, so other pages need no copy for them."""
    if not printed:
        return

    with context.db() as db:
        # Locked: two pages of one file can be recognised at the same time.
        document = db.get(DocumentInfo, content_id, with_for_update=True)

        if document:
            merged = printed.union(document.reader_warnings or [])
            document.reader_warnings = sorted(merged)[:MAX_REMEMBERED_WARNINGS]


# ---------------------------------------------------------------- images


def _read_image(context: JobContext, payload: ReadPayload) -> Json:
    handle = open_for_job(context, payload.content_id)
    facts = None
    failure = None

    try:
        _check_picture_size(handle)
        copy = copy_to_scratch(context, handle)
        _check_picture_type(copy)
        facts, small_copy = read_picture(copy, max_side=pictures.THUMBNAIL_SIZE, workdir=context.scratch_dir)
    except pictures.BrokenImage as error:
        failure = error

    values: Json = {
        "state": "failed" if failure else "ok",
        "format": facts.format if facts else None,
        "width": facts.width if facts else None,
        "height": facts.height if facts else None,
        "orientation": facts.orientation if facts else None,
        "taken_local": facts.taken_local if facts else None,
        "taken_utc_offset_minutes": facts.taken_utc_offset_minutes if facts else None,
        "error_code": failure.code if failure else None,
        "error_detail": failure.detail if failure else None,
    }

    with context.db() as db:
        if failure:
            _keep_good_result(db.get(ImageInfo, payload.content_id), failure)

        if facts:
            with Image.open(small_copy, formats=("PNG",)) as thumbnail:
                store.save_picture(db, payload.content_id, "thumbnail", store.THUMBNAIL_KEY, thumbnail)

        db.execute(
            insert(ImageInfo)
            .values(content_id=payload.content_id, **values)
            .on_conflict_do_update(index_elements=[ImageInfo.content_id], set_=values)
        )
        _forget_reading(db, payload)

        if facts:
            _request_recognition(db, payload, [1], handle)

    return {"state": values["state"]}


def _check_picture_size(handle: ContentHandle) -> None:
    if handle.facts.size_bytes == 0:
        raise pictures.BrokenImage("empty", "This file is empty.")

    if handle.facts.size_bytes > pictures.MAX_FILE_BYTES:
        raise pictures.BrokenImage("too_large", "This picture is too large to open safely.")


def _check_picture_type(copy: Path) -> None:
    with copy.open("rb") as file:
        detected = detect_type(file.read(HEADER_BYTES))

    if detected in (None, "pdf"):
        raise pictures.BrokenImage("not_an_image", "This file is not a picture, whatever its name says.")


# ---------------------------------------------------------------- PDFs


def _read_pdf(context: JobContext, payload: ReadPayload) -> Json:
    handle = open_for_job(context, payload.content_id)
    copy = None
    facts = None
    texts: dict[int, str] = {}
    failure = None

    context.progress(0, unit="pages", stage="reading")

    try:
        _check_pdf_size(handle)
        copy = copy_to_scratch(context, handle)
        _check_pdf_type(copy)
        facts = pdfs.read_facts(copy, context.scratch_dir)
        texts = pdfs.read_page_texts(copy, facts.page_count, context.scratch_dir)
    except pdfs.UnreadablePdf as error:
        failure = error
    except ToolMissing as error:
        raise PermanentJobError("not_installed", "The PDF reader is not installed.") from error

    values: Json = {
        "state": failure.state if failure else "ok",
        "title": facts.title if facts else None,
        "page_count": facts.page_count if facts else None,
        "recognition_read_to": min(facts.page_count, MAX_RENDERED_PAGES) if facts and not failure else None,
        "error_code": failure.code if failure else None,
        "error_detail": failure.detail if failure else None,
        "extracted_at": clock.now(),
    }

    # One transaction: a half-read PDF is never presented as complete.
    with context.db() as db:
        if failure:
            _keep_good_result(db.get(DocumentInfo, payload.content_id), failure)

        db.execute(
            insert(DocumentInfo)
            .values(content_id=payload.content_id, **values)
            .on_conflict_do_update(index_elements=[DocumentInfo.content_id], set_=values)
        )
        db.execute(
            delete(DocumentPage).where(
                DocumentPage.content_id == payload.content_id, DocumentPage.text_source == "embedded"
            )
        )

        for page_number, text in texts.items():
            _store_page(db, payload.content_id, page_number, text, "embedded")

        _forget_reading(db, payload)

        if facts and not failure:
            last_page = min(facts.page_count, MAX_RENDERED_PAGES)
            silent_pages = [number for number in range(1, last_page + 1) if number not in texts]
            _request_recognition(db, payload, silent_pages, handle)

    if copy and facts:
        _render_pages(context, payload.content_id, copy, facts.page_count)

    return {"state": values["state"], "pages": values["page_count"]}


def _check_pdf_size(handle: ContentHandle) -> None:
    if handle.facts.size_bytes == 0:
        raise pdfs.UnreadablePdf("damaged", "empty", "This file is empty.")

    if handle.facts.size_bytes > pdfs.MAX_FILE_BYTES:
        raise pdfs.UnreadablePdf("unparsed", "too_large", "This PDF is too large to read.")


def _check_pdf_type(copy: Path) -> None:
    with copy.open("rb") as file:
        header = file.read(HEADER_BYTES)

    # By content: a web page named .pdf is not handed to the reader.
    if b"%PDF-" not in header:
        raise pdfs.UnreadablePdf("damaged", "not_a_pdf", "This file is not a PDF, whatever its name says.")


def _render_pages(context: JobContext, content_id: UUID, copy: Path, page_count: int) -> bool:
    """False when a picture that was made before could not be drawn again. Its record stays."""
    last_page = min(page_count, MAX_RENDERED_PAGES)
    is_complete = True

    for page_number in range(1, last_page + 1):
        context.check_stop()

        # The small picture shows the first page.
        with context.db() as db:
            drawn = store.find_picture(db, content_id, "page_image", store.page_key(page_number))
            needs_small = page_number == 1 and not store.find_picture(
                db, content_id, "thumbnail", store.THUMBNAIL_KEY
            )

        if drawn is not None:
            if needs_small:
                with Image.open(drawn) as picture, context.db() as db:
                    _save_small_picture(db, content_id, picture.convert("RGB"))

            continue

        image = None

        with suppress(*READER_ERRORS):
            rendered = pdfs.render_page(
                copy,
                page_number,
                longest_side=PAGE_PICTURE_SIDE,
                workdir=context.scratch_dir,
            )

            with Image.open(rendered, formats=("PNG",)) as picture:
                image = picture.convert("RGB")

            rendered.unlink()

        with context.db() as db:
            if image is not None:
                store.save_picture(db, content_id, "page_image", store.page_key(page_number), image)

                if needs_small:
                    _save_small_picture(db, content_id, image)
            elif store.is_made(db, content_id, "page_image", store.page_key(page_number)):
                # A failure now says nothing against what was drawn before.
                is_complete = False
            else:
                store.record_failure(db, content_id, "page_image", store.page_key(page_number), "failed")

        context.progress(page_number, last_page, unit="pages", stage="drawing pages")

    return is_complete


def _save_small_picture(db: Session, content_id: UUID, page: Image.Image) -> None:
    page.thumbnail((pictures.THUMBNAIL_SIZE, pictures.THUMBNAIL_SIZE))
    store.save_picture(db, content_id, "thumbnail", store.THUMBNAIL_KEY, page)


# ---------------------------------------------------------------- shared


@contextmanager
def _recorded_reading(context: JobContext, payload: ReadPayload) -> Iterator[None]:
    """Keeps in the database why a file has no result, apart from what a readable file turned out to be."""
    _record_reading(context, payload, "running")

    try:
        yield
    except LeaseLost:
        raise
    except JobCancelled:
        _record_cancelled_reading(context, payload)
        raise
    except STOPPED_BY_REQUEST:
        with context.db() as db:
            _forget_reading(db, payload)
        raise
    except JobError as error:
        _record_reading(context, payload, "failed", error.code, error.detail)
        raise
    except Exception:
        _record_reading(context, payload, "failed", UNEXPECTED_CODE, UNEXPECTED_DETAIL)
        raise


def _record_reading(
    context: JobContext,
    payload: ReadPayload,
    state: str,
    error_code: str | None = None,
    error_detail: str | None = None,
) -> None:
    values: Json = {
        "state": state,
        "error_code": error_code,
        "error_detail": error_detail,
        "updated_at": clock.now(),
    }

    with context.db() as db:
        db.execute(
            insert(DocumentReading)
            .values(content_id=payload.content_id, kind=payload.kind, **values)
            .on_conflict_do_update(
                index_elements=[DocumentReading.content_id, DocumentReading.kind], set_=values
            )
        )


def _record_cancelled_reading(context: JobContext, payload: ReadPayload) -> None:
    info_table = ImageInfo if payload.kind == "image" else DocumentInfo

    with context.db() as db:
        # Cancelled while drawing page pictures, or on a second look: the earlier result stands.
        if db.get(info_table, payload.content_id) is not None:
            _forget_reading(db, payload)
            return

    _record_reading(context, payload, "failed", CANCELLED_CODE, READING_CANCELLED)


def _forget_reading(db: Session, payload: ReadPayload) -> None:
    db.execute(
        delete(DocumentReading).where(
            DocumentReading.content_id == payload.content_id, DocumentReading.kind == payload.kind
        )
    )


def _keep_good_result(
    known: ImageInfo | DocumentInfo | None, failure: pictures.BrokenImage | pdfs.UnreadablePdf
) -> None:
    if known is not None and known.state == "ok" and failure.code in MAY_PASS_CODES:
        raise RetryableJobError(failure.code, failure.detail)


def _request_recognition(
    db: Session, payload: ReadPayload, page_numbers: list[int], handle: ContentHandle
) -> None:
    """Queues recognition for pages that have no result yet. Call it last in the transaction."""
    finished = set(
        db.scalars(
            select(TextRecognition.page_number).where(
                TextRecognition.content_id == payload.content_id,
                TextRecognition.state.in_(("found", "nothing")),
            )
        )
    )
    wanted = [number for number in page_numbers if number not in finished]

    for page_number in wanted:
        _set_recognition(db, payload.content_id, page_number, "pending")

    for page_number in wanted:
        queue_recognition(
            db,
            RecognisePayload(content_id=payload.content_id, kind=payload.kind, page_number=page_number),
            source_id=handle.entry.source_id,
            entry_id=handle.entry.id,
        )


def _store_recognised_text(db: Session, payload: RecognisePayload, text: str) -> None:
    if text:
        _store_page(db, payload.content_id, payload.page_number, text, "ocr")
    else:
        db.execute(
            delete(DocumentPage).where(
                DocumentPage.content_id == payload.content_id,
                DocumentPage.page_number == payload.page_number,
                DocumentPage.text_source == "ocr",
            )
        )

    _set_recognition(db, payload.content_id, payload.page_number, "found" if text else "nothing")


def _store_page(db: Session, content_id: UUID, page_number: int, text: str, text_source: TextSource) -> None:
    statement = insert(DocumentPage).values(
        id=new_id(), content_id=content_id, page_number=page_number, text=text, text_source=text_source
    )
    db.execute(
        statement.on_conflict_do_update(
            index_elements=[DocumentPage.content_id, DocumentPage.page_number, DocumentPage.text_source],
            set_={"text": text},
        )
    )


def _start_recognition(context: JobContext, payload: RecognisePayload) -> bool:
    """False when there is a result already, which a repeated job must not put at risk."""
    with context.db() as db:
        known = db.get(TextRecognition, (payload.content_id, payload.page_number))

        if known is not None and known.state in ("found", "nothing"):
            return False

        _set_recognition(db, payload.content_id, payload.page_number, "pending", started=True)

    return True


def _fail_recognition(context: JobContext, payload: RecognisePayload, code: str, detail: str) -> None:
    with context.db() as db:
        _set_recognition(db, payload.content_id, payload.page_number, "failed", code, detail)


def _set_recognition(
    db: Session,
    content_id: UUID,
    page_number: int,
    state: str,
    error_code: str | None = None,
    error_detail: str | None = None,
    *,
    started: bool = False,
) -> None:
    now = clock.now()
    values: Json = {
        "state": state,
        "started_at": now if started else None,
        "languages": recognition.get_recognition_settings().languages,
        "error_code": error_code,
        "error_detail": error_detail,
        "updated_at": now,
    }
    db.execute(
        insert(TextRecognition)
        .values(content_id=content_id, page_number=page_number, **values)
        .on_conflict_do_update(
            index_elements=[TextRecognition.content_id, TextRecognition.page_number], set_=values
        )
    )
