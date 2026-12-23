"""Opening files that are not video, by the id of their entry."""

from collections.abc import Iterator
from datetime import datetime
from typing import Any, BinaryIO, Literal
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Response
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from runback.core.db import DbSession
from runback.core.errors import NotFound
from runback.documents import service
from runback.documents.detect import HEADER_BYTES, INLINE_MIME_TYPES, detect_type
from runback.documents.models import RecognitionState, TextSource
from runback.sources.models import Entry

router = APIRouter(prefix="/documents", tags=["documents"])

CHUNK_BYTES = 256 * 1024

# Applied to every file answer. The sandbox keeps a file from acting as a page of this app.
SAFETY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cache-Control": "private, no-cache",
}

# "waiting": not read yet. "unsupported": the app does not open this kind of file.
FileState = Literal["ok", "waiting", "locked", "damaged", "unparsed", "unsupported"]

BINARY_RESPONSE: dict[int | str, dict[str, Any]] = {
    200: {"content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}
}


class ImageDetails(BaseModel):
    format: str | None
    width: int | None
    height: int | None
    orientation: int | None
    # As written in the file, without a time zone.
    taken_local: datetime | None
    taken_utc_offset_minutes: int | None
    # None until recognition was asked for.
    text_state: RecognitionState | None
    recognised_text: str | None


class PdfDetails(BaseModel):
    title: str | None
    page_count: int | None
    pages_with_text: int
    # Pages still waiting for recognition: until it is 0, "no results" is not final.
    pages_waiting_for_text: int


class FileDetails(BaseModel):
    entry_id: UUID
    content_id: UUID | None
    name: str
    relative_path: str
    extension: str | None
    media_kind: str | None
    size_bytes: int | None
    modified_at: datetime | None
    parent_id: UUID | None
    hidden: bool
    availability: service.Availability
    state: FileState
    error_code: str | None
    error_detail: str | None
    has_thumbnail: bool
    image: ImageDetails | None = None
    pdf: PdfDetails | None = None
    previous_image_id: UUID | None = None
    next_image_id: UUID | None = None


class PageDetails(BaseModel):
    page_number: int
    page_count: int
    text: str | None
    # "ocr": read from the page picture, so it may hold mistakes.
    text_source: TextSource | None
    recognition_state: RecognitionState | None
    has_picture: bool


@router.get("/files/{entry_id}")
def get_file_details(entry_id: UUID, db: DbSession) -> FileDetails:
    entry = service.find_entry(db, entry_id)
    details = _basic_details(db, entry)

    if entry.media_kind == "image":
        _add_image_details(db, entry, details)
    elif entry.media_kind == "pdf":
        _add_pdf_details(db, entry, details)

    return details


@router.get("/files/{entry_id}/original", response_class=StreamingResponse, responses=BINARY_RESPONSE)
def get_original_file(entry_id: UUID, db: DbSession, download: bool = False) -> StreamingResponse:
    """The file exactly as it is. Shown in the browser only when its content is a picture or a PDF."""
    entry = service.find_entry(db, entry_id)
    handle = service.open_original(db, entry)
    file = service.open_file(handle)

    detected = detect_type(file.read(HEADER_BYTES))
    file.seek(0)
    mime_type = INLINE_MIME_TYPES.get(detected) if detected else None
    inline = mime_type is not None and not download
    disposition = "inline" if inline else "attachment"
    file_name = quote(entry.name.encode("utf-8", "replace"), safe="")

    headers = {
        **SAFETY_HEADERS,
        "Content-Disposition": f"{disposition}; filename*=UTF-8''{file_name}",
        "Content-Length": str(handle.facts.size_bytes),
    }

    return StreamingResponse(
        _chunks(file, handle.facts.size_bytes),
        media_type=mime_type if inline else "application/octet-stream",
        headers=headers,
    )


@router.get("/files/{entry_id}/thumbnail", response_class=FileResponse, responses=BINARY_RESPONSE)
def get_thumbnail(entry_id: UUID, db: DbSession) -> FileResponse:
    entry = service.find_entry(db, entry_id)
    path = service.find_thumbnail(db, entry.content_id) if entry.content_id else None

    if path is None:
        raise NotFound("There is no small picture of this file.", code="thumbnail_not_found")

    return FileResponse(path, media_type="image/webp", headers=SAFETY_HEADERS)


@router.get("/files/{entry_id}/pages/{page_number}")
def get_page_details(entry_id: UUID, page_number: int, db: DbSession) -> PageDetails:
    entry = service.find_entry(db, entry_id)
    content_id, page_count = _require_page(db, entry, page_number)
    page = service.get_page(db, content_id, page_number)
    recognition = service.get_recognitions(db, content_id).get(page_number)

    return PageDetails(
        page_number=page_number,
        page_count=page_count,
        text=page.text if page else None,
        text_source=page.text_source if page else None,
        recognition_state=recognition.state if recognition else None,
        has_picture=service.find_page_picture(db, content_id, page_number) is not None,
    )


@router.get(
    "/files/{entry_id}/pages/{page_number}/picture",
    response_class=FileResponse,
    responses=BINARY_RESPONSE,
)
def get_page_picture(entry_id: UUID, page_number: int, db: DbSession) -> FileResponse:
    entry = service.find_entry(db, entry_id)
    content_id, _page_count = _require_page(db, entry, page_number)
    path = service.find_page_picture(db, content_id, page_number)

    if path is None:
        raise NotFound("There is no picture of this page.", code="page_picture_not_found")

    return FileResponse(path, media_type="image/webp", headers=SAFETY_HEADERS)


@router.post("/files/{entry_id}/retry", status_code=202, response_class=Response)
def retry_file(entry_id: UUID, db: DbSession) -> None:
    service.retry_reading(db, service.find_entry(db, entry_id))


def _basic_details(db: Session, entry: Entry) -> FileDetails:
    readable_kind = entry.media_kind in ("image", "pdf")
    has_thumbnail = bool(entry.content_id and service.find_thumbnail(db, entry.content_id))

    return FileDetails(
        entry_id=entry.id,
        content_id=entry.content_id,
        name=entry.name,
        relative_path=entry.relative_path,
        extension=entry.extension,
        media_kind=entry.media_kind,
        size_bytes=entry.size_bytes,
        modified_at=entry.modified_at,
        parent_id=entry.parent_id,
        hidden=entry.hidden_at is not None,
        availability=service.describe_availability(db, entry),
        state="waiting" if readable_kind else "unsupported",
        error_code=None,
        error_detail=None,
        has_thumbnail=has_thumbnail,
    )


def _add_image_details(db: Session, entry: Entry, details: FileDetails) -> None:
    details.previous_image_id, details.next_image_id = service.neighbour_images(db, entry)
    info = service.get_image_info(db, entry.content_id) if entry.content_id else None

    if info is None:
        return

    recognition = service.get_recognitions(db, info.content_id).get(1)
    page = service.get_page(db, info.content_id, 1)

    details.state = "ok" if info.state == "ok" else "damaged"
    details.error_code = info.error_code
    details.error_detail = info.error_detail
    details.image = ImageDetails(
        format=info.format,
        width=info.width,
        height=info.height,
        orientation=info.orientation,
        taken_local=info.taken_local,
        taken_utc_offset_minutes=info.taken_utc_offset_minutes,
        text_state=recognition.state if recognition else None,
        recognised_text=page.text if page else None,
    )


def _add_pdf_details(db: Session, entry: Entry, details: FileDetails) -> None:
    info = service.get_document_info(db, entry.content_id) if entry.content_id else None

    if info is None:
        return

    recognitions = service.get_recognitions(db, info.content_id)

    details.state = info.state
    details.error_code = info.error_code
    details.error_detail = info.error_detail
    details.pdf = PdfDetails(
        title=info.title,
        page_count=info.page_count,
        pages_with_text=service.count_text_pages(db, info.content_id),
        pages_waiting_for_text=sum(row.state == "pending" for row in recognitions.values()),
    )


def _require_page(db: Session, entry: Entry, page_number: int) -> tuple[UUID, int]:
    info = service.get_document_info(db, entry.content_id) if entry.content_id else None

    if info is None or info.page_count is None or not 1 <= page_number <= info.page_count:
        raise NotFound("This page does not exist.", code="page_not_found")

    return info.content_id, info.page_count


def _chunks(file: BinaryIO, size_bytes: int) -> Iterator[bytes]:
    # Never more than announced, even when the file grows while it is sent.
    remaining = size_bytes

    with file:
        while remaining > 0:
            chunk = file.read(min(CHUNK_BYTES, remaining))

            if not chunk:
                return

            remaining -= len(chunk)
            yield chunk
