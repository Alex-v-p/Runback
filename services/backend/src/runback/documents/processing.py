"""What the two jobs do. Both give the same end result when they are repeated."""

from contextlib import suppress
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
from runback.documents.models import DocumentInfo, DocumentPage, ImageInfo, TextRecognition
from runback.documents.tools import ToolFailed, ToolMissing, ToolTimedOut
from runback.documents.work import ReadPayload, RecognisePayload, queue_recognition
from runback.jobs.contracts import JobContext, JobError, PermanentJobError, RetryableJobError
from runback.sources.contracts import ContentHandle, ContentUnavailable, FileSourceError
from runback.sources.service import REASON_BY_FILE_ERROR, open_content

MAX_RENDERED_PAGES = 500
# Longest side in pixels of a stored page picture, and of the sharper one made for recognition.
PAGE_PICTURE_SIDE = 1600
RECOGNITION_SIDE = 2400

# These can pass by themselves; the other reasons need the owner or a scan first.
TEMPORARY_REASONS = ("offline", "unreadable")

UNAVAILABLE_DETAILS = {
    "offline": "The folder with this file is offline.",
    "denied": "The app is not allowed to read this file.",
    "unreadable": "The file could not be read.",
    "changed": "This file changed. It is read again after the next scan.",
    "missing": "This file is not there any more.",
    "unknown": "No location of this file is known.",
}


def read_file(context: JobContext, payload: ReadPayload) -> Json:
    if payload.kind == "image":
        return _read_image(context, payload)

    return _read_pdf(context, payload)


def recognise(context: JobContext, payload: RecognisePayload) -> Json:
    handle = _open(context, payload.content_id)

    try:
        if payload.kind == "image":
            text = recognition.recognise_text(handle.local_path(), workdir=context.scratch_dir)
        else:
            picture = pdfs.render_page(
                handle.local_path(),
                payload.page_number,
                longest_side=RECOGNITION_SIDE,
                workdir=context.scratch_dir,
            )
            text = recognition.recognise_text(picture, workdir=context.scratch_dir)
    except ToolMissing as error:
        _fail_recognition(context, payload, "not_installed", "Text recognition is not installed.")
        raise PermanentJobError("not_installed", "Text recognition is not installed.") from error
    except (ToolFailed, ToolTimedOut, pictures.BrokenImage, OSError) as error:
        detail = "The text in this picture could not be recognised."
        _fail_recognition(context, payload, "recognition_failed", detail)
        raise PermanentJobError("recognition_failed", detail) from error

    with context.db() as db:
        _store_recognised_text(db, payload, text)

    return {"state": "found" if text else "nothing"}


# ---------------------------------------------------------------- images


def _read_image(context: JobContext, payload: ReadPayload) -> Json:
    handle = _open(context, payload.content_id)
    facts = None
    failure = None

    try:
        if handle.facts.size_bytes == 0:
            raise pictures.BrokenImage("empty", "This file is empty.")

        if handle.facts.size_bytes > pictures.MAX_FILE_BYTES:
            raise pictures.BrokenImage("too_large", "This picture is too large to open safely.")

        with handle.open() as file:
            if detect_type(file.read(HEADER_BYTES)) in (None, "pdf"):
                detail = "This file is not a picture, whatever its name says."
                raise pictures.BrokenImage("not_an_image", detail)

            file.seek(0)
            facts, upright = pictures.open_upright(file, max_side=pictures.THUMBNAIL_SIZE)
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
        if facts:
            thumbnail = pictures.flatten(upright)
            thumbnail.thumbnail((pictures.THUMBNAIL_SIZE, pictures.THUMBNAIL_SIZE))
            store.save_picture(db, payload.content_id, "thumbnail", store.THUMBNAIL_KEY, thumbnail)

        db.execute(
            insert(ImageInfo)
            .values(content_id=payload.content_id, **values)
            .on_conflict_do_update(index_elements=[ImageInfo.content_id], set_=values)
        )

        if facts:
            _request_recognition(db, payload, [1], handle)

    return {"state": values["state"]}


# ---------------------------------------------------------------- PDFs


def _read_pdf(context: JobContext, payload: ReadPayload) -> Json:
    handle = _open(context, payload.content_id)
    facts = None
    texts: dict[int, str] = {}
    failure = None

    context.progress(0, unit="pages", stage="reading")

    try:
        _check_pdf_file(handle)
        facts = pdfs.read_facts(handle.local_path(), context.scratch_dir)
        texts = pdfs.read_page_texts(handle.local_path(), facts.page_count, context.scratch_dir)
    except pdfs.UnreadablePdf as error:
        failure = error
    except ToolMissing as error:
        raise PermanentJobError("not_installed", "The PDF reader is not installed.") from error

    values: Json = {
        "state": failure.state if failure else "ok",
        "title": facts.title if facts else None,
        "page_count": facts.page_count if facts else None,
        "error_code": failure.code if failure else None,
        "error_detail": failure.detail if failure else None,
        "extracted_at": clock.now(),
    }

    # One transaction: a half-read PDF is never presented as complete.
    with context.db() as db:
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

        if facts and not failure:
            # Pages beyond the rendering limit are not recognised either.
            last_page = min(facts.page_count, MAX_RENDERED_PAGES)
            silent_pages = [number for number in range(1, last_page + 1) if number not in texts]
            _request_recognition(db, payload, silent_pages, handle)

    if facts:
        _render_pages(context, payload.content_id, handle, facts.page_count)

    return {"state": values["state"], "pages": values["page_count"]}


def _check_pdf_file(handle: ContentHandle) -> None:
    if handle.facts.size_bytes == 0:
        raise pdfs.UnreadablePdf("damaged", "empty", "This file is empty.")

    if handle.facts.size_bytes > pdfs.MAX_FILE_BYTES:
        raise pdfs.UnreadablePdf("unparsed", "too_large", "This PDF is too large to read.")

    with handle.open() as file:
        header = file.read(1024)

    # By content: a web page named .pdf is not handed to the reader.
    if b"%PDF-" not in header:
        raise pdfs.UnreadablePdf("damaged", "not_a_pdf", "This file is not a PDF, whatever its name says.")


def _render_pages(context: JobContext, content_id: UUID, handle: ContentHandle, page_count: int) -> None:
    last_page = min(page_count, MAX_RENDERED_PAGES)

    for page_number in range(1, last_page + 1):
        context.check_stop()

        with context.db() as db:
            if store.find_picture(db, content_id, "page_image", store.page_key(page_number)):
                continue

        image = None

        with suppress(ToolFailed, ToolTimedOut, OSError):
            rendered = pdfs.render_page(
                handle.local_path(),
                page_number,
                longest_side=PAGE_PICTURE_SIDE,
                workdir=context.scratch_dir,
            )

            with Image.open(rendered, formats=("PNG",)) as picture:
                image = picture.convert("RGB")

            rendered.unlink()

        with context.db() as db:
            if image is None:
                store.record_failure(db, content_id, "page_image", store.page_key(page_number), "failed")
            else:
                store.save_picture(db, content_id, "page_image", store.page_key(page_number), image)

                if page_number == 1:
                    image.thumbnail((pictures.THUMBNAIL_SIZE, pictures.THUMBNAIL_SIZE))
                    store.save_picture(db, content_id, "thumbnail", store.THUMBNAIL_KEY, image)

        context.progress(page_number, last_page, unit="pages", stage="drawing pages")


# ---------------------------------------------------------------- shared


def _open(context: JobContext, content_id: UUID) -> ContentHandle:
    try:
        with context.db() as db:
            handle = open_content(db, content_id)

        # A file can pass the checks and still refuse to open. That is not damage.
        handle.open().close()
    except ContentUnavailable as error:
        raise _unavailable(error.reason) from error
    except FileSourceError as error:
        raise _unavailable(REASON_BY_FILE_ERROR[error.code]) from error

    return handle


def _unavailable(reason: str) -> JobError:
    kind = RetryableJobError if reason in TEMPORARY_REASONS else PermanentJobError

    return kind(f"file_{reason}", UNAVAILABLE_DETAILS[reason])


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


def _store_page(db: Session, content_id: UUID, page_number: int, text: str, text_source: str) -> None:
    statement = insert(DocumentPage).values(
        id=new_id(), content_id=content_id, page_number=page_number, text=text, text_source=text_source
    )
    # Recognised text never replaces embedded text; the other way round it may.
    replaceable = DocumentPage.text_source == "ocr"
    db.execute(
        statement.on_conflict_do_update(
            index_elements=[DocumentPage.content_id, DocumentPage.page_number],
            set_={"text": text, "text_source": text_source},
            where=replaceable,
        )
    )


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
) -> None:
    values: Json = {
        "state": state,
        "languages": recognition.get_recognition_settings().languages,
        "error_code": error_code,
        "error_detail": error_detail,
        "updated_at": clock.now(),
    }
    db.execute(
        insert(TextRecognition)
        .values(content_id=content_id, page_number=page_number, **values)
        .on_conflict_do_update(
            index_elements=[TextRecognition.content_id, TextRecognition.page_number], set_=values
        )
    )
