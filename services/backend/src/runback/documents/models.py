"""What is known about images and PDFs, and the searchable text of PDF pages."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Computed, DateTime, ForeignKey, Index, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import TSVECTOR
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
    error_code: Mapped[str | None] = mapped_column(Text)
    error_detail: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (one_of("state", ImageState),)


class DocumentInfo(Base):
    __tablename__ = "document_info"

    content_id: Mapped[UUID] = mapped_column(ForeignKey("content.id"), primary_key=True)
    state: Mapped[DocumentState] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    page_count: Mapped[int | None]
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
    # 'simple': no stemming, because names and languages are mixed.
    search: Mapped[Any] = mapped_column(
        TSVECTOR, Computed("to_tsvector('simple'::regconfig, text)", persisted=True)
    )

    __table_args__ = (
        one_of("text_source", TextSource),
        UniqueConstraint("content_id", "page_number"),
        Index("ix_document_page_search", "search", postgresql_using="gin"),
    )


class TextRecognition(Base):
    """How far text recognition got with a page, or with an image (page 1).

    The text it finds is a `DocumentPage` with `text_source` "ocr".
    """

    __tablename__ = "text_recognition"

    content_id: Mapped[UUID] = mapped_column(ForeignKey("content.id"), primary_key=True)
    page_number: Mapped[int] = mapped_column(primary_key=True)
    state: Mapped[RecognitionState] = mapped_column(Text, default="pending")
    languages: Mapped[str] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(Text)
    error_detail: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(default=clock.now)

    __table_args__ = (one_of("state", RecognitionState),)
