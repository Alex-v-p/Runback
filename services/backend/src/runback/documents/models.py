"""What is known about images and PDFs, and the searchable text of PDF pages."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import REAL, Computed, DateTime, ForeignKey, Index, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from runback.core import clock
from runback.core.db import Base
from runback.core.enums import one_of
from runback.core.ids import new_id

ImageState = Literal["ok", "failed"]
DocumentState = Literal["ok", "locked", "damaged", "unparsed"]
TextSource = Literal["embedded", "ocr"]
# "pending": not recognised yet. "nothing": looked, found no text.
RecognitionState = Literal["pending", "found", "nothing", "failed"]
ReadableKind = Literal["image", "pdf"]
ReadingState = Literal["running", "failed"]
PagePictureState = Literal["pending", "ready", "failed"]


class ImageInfo(Base):
    __tablename__ = "image_info"

    content_id: Mapped[UUID] = mapped_column(ForeignKey("content.id"), primary_key=True)
    state: Mapped[ImageState] = mapped_column(Text)
    format: Mapped[str | None] = mapped_column(Text)
    width: Mapped[int | None]
    height: Mapped[int | None]
    orientation: Mapped[int | None]
    # As written in the file, which usually names no time zone. Never converted to UTC.
    taken_local: Mapped[datetime | None] = mapped_column(DateTime(timezone=False))
    # Only when the file states it.
    taken_utc_offset_minutes: Mapped[int | None]
    # Whether the file states where it was taken. The place itself is never stored.
    has_location: Mapped[bool | None]
    is_animated: Mapped[bool | None]
    # Of a TIFF, which can hold several pages. NULL: not looked at.
    page_count: Mapped[int | None]
    error_code: Mapped[str | None] = mapped_column(Text)
    error_detail: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (one_of("state", ImageState),)


class DocumentInfo(Base):
    __tablename__ = "document_info"

    content_id: Mapped[UUID] = mapped_column(ForeignKey("content.id"), primary_key=True)
    state: Mapped[DocumentState] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    page_count: Mapped[int | None]
    # Long documents are read up to a limit: the last page that may go to text recognition. A later
    # page without embedded text was left out.
    recognition_read_to: Mapped[int | None]
    # Kinds of warnings Poppler also prints for a complete copy of this file.
    reader_warnings: Mapped[list[str] | None] = mapped_column(JSONB(none_as_null=True))
    error_code: Mapped[str | None] = mapped_column(Text)
    error_detail: Mapped[str | None] = mapped_column(Text)
    extracted_at: Mapped[datetime] = mapped_column(default=clock.now)

    __table_args__ = (one_of("state", DocumentState),)


class DocumentPage(Base):
    __tablename__ = "document_page"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    content_id: Mapped[UUID] = mapped_column(ForeignKey("content.id"))
    # Starts at 1, like the page numbers a PDF viewer shows.
    page_number: Mapped[int]
    text: Mapped[str] = mapped_column(Text)
    text_source: Mapped[TextSource] = mapped_column(Text)
    # Where each word stands on the page: `[word, left, top, width, height]` as parts of the page size.
    word_boxes: Mapped[list[Any] | None] = mapped_column(JSONB(none_as_null=True))
    # 'simple': no stemming, because names and languages are mixed.
    search: Mapped[Any] = mapped_column(
        TSVECTOR, Computed("to_tsvector('simple'::regconfig, text)", persisted=True)
    )

    __table_args__ = (
        one_of("text_source", TextSource),
        # A page can have both texts. Neither replaces the other.
        UniqueConstraint("content_id", "page_number", "text_source"),
        Index("ix_document_page_search", "search", postgresql_using="gin"),
    )


class DocumentPageInfo(Base):
    """A page of a PDF apart from its text, which a scan may not have."""

    __tablename__ = "document_page_info"

    content_id: Mapped[UUID] = mapped_column(ForeignKey("content.id"), primary_key=True)
    page_number: Mapped[int] = mapped_column(primary_key=True)
    # The paper size as shown, so after rotation. A point is 1/72 inch.
    width_points: Mapped[float | None] = mapped_column(REAL)
    height_points: Mapped[float | None] = mapped_column(REAL)
    picture_state: Mapped[PagePictureState] = mapped_column(Text, default="pending")
    picture_error_code: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (one_of("picture_state", PagePictureState),)


class TextRecognition(Base):
    """How far text recognition got with a page, or with an image (page 1).

    The text it finds is a `DocumentPage` with `text_source` "ocr".
    """

    __tablename__ = "text_recognition"

    content_id: Mapped[UUID] = mapped_column(ForeignKey("content.id"), primary_key=True)
    page_number: Mapped[int] = mapped_column(primary_key=True)
    state: Mapped[RecognitionState] = mapped_column(Text, default="pending")
    languages: Mapped[str] = mapped_column(Text)
    # Set while a worker is busy with it, so that work that was cut off can be found.
    started_at: Mapped[datetime | None]
    error_code: Mapped[str | None] = mapped_column(Text)
    error_detail: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(default=clock.now)

    __table_args__ = (one_of("state", RecognitionState),)


class DocumentReading(Base):
    """Reading that is busy, or that ended without a result, for instance because the source is offline.

    What a readable file turned out to be is in `ImageInfo` or `DocumentInfo`; then this row is gone.
    """

    __tablename__ = "document_reading"

    content_id: Mapped[UUID] = mapped_column(ForeignKey("content.id"), primary_key=True)
    # Files with the same bytes can have names of different kinds.
    kind: Mapped[ReadableKind] = mapped_column(Text, primary_key=True)
    state: Mapped[ReadingState] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(Text)
    error_detail: Mapped[str | None] = mapped_column(Text)
    # After the third try nothing happens until the next check. An absent source uses up no try.
    tries: Mapped[int] = mapped_column(default=0)
    last_tried_at: Mapped[datetime | None]
    next_try_at: Mapped[datetime | None]
    updated_at: Mapped[datetime] = mapped_column(default=clock.now)

    __table_args__ = (one_of("kind", ReadableKind), one_of("state", ReadingState))
