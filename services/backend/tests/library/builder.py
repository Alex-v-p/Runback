"""Builds library rows the way a finished scan leaves them, without a scanner or files."""

from collections.abc import Sequence
from datetime import datetime, timedelta
from pathlib import PurePosixPath
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.core import clock
from runback.core.db import Base
from runback.core.enums import MediaKind
from runback.core.names import name_key, natural_sort_key
from runback.documents.models import DocumentInfo, DocumentPage, ImageInfo, TextSource
from runback.games.models import Game, GameAssignment, Playthrough, Recording, Rendition
from runback.media.models import MediaProbe
from runback.sources.models import Content, Dataset, Entry, EntryContent, Source

MEDIA_KINDS: dict[str, MediaKind] = {
    ".mp4": "video",
    ".mkv": "video",
    ".png": "image",
    ".jpg": "image",
    ".pdf": "pdf",
}


class LibraryBuilder:
    def __init__(self, db: Session) -> None:
        self.db = db

    # ---- places

    def source(self, key: str) -> Source:
        source = Source(key=key, display_name=key, root_path=key, origin="demo", health="healthy")
        self._add(source)
        self._add(Dataset(source_id=source.id, relative_path="", display_name=key, health="healthy"))

        return source

    def folder(self, source: Source, path: str) -> Entry:
        """With its parents. A folder at the top that is named after a year is a dataset of its own."""
        existing = self.find(source, path)

        if existing is not None:
            return existing

        parent = self._parent(source, path)

        if parent is None and path.isdigit():
            self._add(
                Dataset(
                    source_id=source.id,
                    relative_path=path,
                    display_name=path,
                    year=int(path),
                    health="healthy",
                )
            )

        return self._add(self._entry(source, path, parent, kind="directory"))

    def dataset(self, source: Source, path: str) -> Dataset:
        return self.db.scalars(
            select(Dataset).where(Dataset.source_id == source.id, Dataset.relative_path == path)
        ).one()

    def find(self, source: Source, path: str) -> Entry | None:
        return self.db.scalar(
            select(Entry).where(
                Entry.source_id == source.id, Entry.relative_path == path, Entry.presence == "present"
            )
        )

    # ---- files

    def file(self, source: Source, path: str, content: Content | None = None, size: int = 1000) -> Entry:
        media_kind = MEDIA_KINDS.get(PurePosixPath(path).suffix, "other")
        entry = self._entry(source, path, self._parent(source, path), kind="file")
        entry.media_kind = media_kind
        entry.extension = PurePosixPath(path).suffix.removeprefix(".")
        entry.size_bytes = size
        entry.content_id = (content or self.content(media_kind, size)).id
        self._add(entry)
        self._add(EntryContent(entry_id=entry.id, content_id=entry.content_id, reason="first_seen"))

        return entry

    def video(
        self,
        source: Source,
        path: str,
        *,
        duration_ms: int | None = 32_000,
        height: int = 270,
        recorded: datetime | None = None,
    ) -> Entry:
        """A checked video with a recording of its own."""
        entry = self.file(source, path)
        assert entry.content_id is not None
        self.describe_video(entry.content_id, duration_ms=duration_ms, height=height, recorded=recorded)

        return entry

    def describe_video(self, content_id, *, duration_ms=32_000, height=270, recorded=None) -> Recording:
        self._add(
            MediaProbe(
                content_id=content_id,
                state="ok",
                duration_ms=duration_ms,
                width=height * 16 // 9,
                height=height,
            )
        )
        recording = Recording(
            origin="suggested",
            recorded_local=recorded,
            recorded_precision="day" if recorded else None,
            recorded_origin="file_name" if recorded else None,
            date_evidence={"dates": []},
        )
        self._add(recording)
        self._add(
            Rendition(
                recording_id=recording.id, content_id=content_id, role="original", link_state="accepted"
            )
        )

        return recording

    def pdf(
        self, source: Source, path: str, pages: Sequence[str], text_source: TextSource = "embedded"
    ) -> Entry:
        entry = self.file(source, path)
        assert entry.content_id is not None
        self.describe_pdf(entry.content_id, pages, text_source)

        return entry

    def describe_pdf(self, content_id, pages: Sequence[str], text_source: TextSource = "embedded") -> None:
        self._add(DocumentInfo(content_id=content_id, state="ok", page_count=len(pages)))
        self.pages(content_id, pages, text_source)

    def pages(self, content_id, pages: Sequence[str], text_source: TextSource) -> None:
        for number, text in enumerate(pages, start=1):
            self._add(
                DocumentPage(content_id=content_id, page_number=number, text=text, text_source=text_source)
            )

    def image(self, source: Source, path: str, *, height: int = 100) -> Entry:
        entry = self.file(source, path)
        self._add(ImageInfo(content_id=entry.content_id, state="ok", width=100, height=height))

        return entry

    def content(self, media_kind: MediaKind, size: int = 1000) -> Content:
        return self._add(
            Content(media_kind=media_kind, size_bytes=size, fingerprint=uuid4().hex, fingerprint_kind="full")
        )

    # ---- what a later scan changes

    def replace(self, entry: Entry, content: Content) -> None:
        """Other bytes at the same path."""
        now = clock.now()
        current = self.db.scalars(
            select(EntryContent).where(EntryContent.entry_id == entry.id, EntryContent.valid_to.is_(None))
        ).one()
        current.valid_to = now
        entry.content_id = content.id
        entry.media_kind = content.media_kind
        self._add(EntryContent(entry_id=entry.id, content_id=content.id, valid_from=now, reason="replaced"))

    def move(self, entry: Entry, source: Source, path: str) -> None:
        moved = self._entry(source, path, self._parent(source, path), kind=entry.kind)

        for field in (
            "source_id",
            "dataset_id",
            "parent_id",
            "name",
            "relative_path",
            "name_key",
            "sort_key",
        ):
            setattr(entry, field, getattr(moved, field))

        self.db.flush()

    # ---- meaning

    def game(self, title: str, *entries: Entry) -> Game:
        game = self._add(Game(title=title, title_key=name_key(title), origin="suggested"))

        for entry in entries:
            self.assign(game, entry)

        return game

    def assign(self, game: Game, entry: Entry) -> None:
        self._add(
            GameAssignment(
                entry_id=entry.id, game_id=game.id, origin="suggested", confidence=0.9, reason="Folder name"
            )
        )

    def playthrough(self, game: Game, *entries: Entry) -> Playthrough:
        playthrough = self._add(Playthrough(game_id=game.id, title="First run", origin="owner"))

        for entry in entries:
            self.recording(entry).playthrough_id = playthrough.id

        self.db.flush()

        return playthrough

    def rendition(self, entry: Entry) -> Rendition:
        return self.db.scalars(select(Rendition).where(Rendition.content_id == entry.content_id)).one()

    def recording(self, entry: Entry) -> Recording:
        return self.db.get_one(Recording, self.rendition(entry).recording_id)

    def pair(self, original: Entry, copy: Entry, *, offset_ms: int = 0, alignment="verified") -> Recording:
        """What confirming a copy does. Returns the recording that the copy had before."""
        target = self.rendition(original)
        moved = self.rendition(copy)
        old_recording = self.db.get_one(Recording, moved.recording_id)
        old_recording.merged_into_id = target.recording_id
        moved.recording_id = target.recording_id
        moved.role = "copy"
        moved.alignment = alignment
        moved.offset_ms = offset_ms
        self.db.flush()

        return old_recording

    def unpair(self, copy: Entry, old_recording: Recording) -> None:
        moved = self.rendition(copy)
        old_recording.merged_into_id = None
        moved.recording_id = old_recording.id
        moved.role = "original"
        moved.alignment = "unverified"
        moved.offset_ms = None
        self.db.flush()

    # ---- helpers

    def _parent(self, source: Source, path: str) -> Entry | None:
        parent_path = str(PurePosixPath(path).parent)

        return None if parent_path == "." else self.folder(source, parent_path)

    def _entry(self, source: Source, path: str, parent: Entry | None, *, kind) -> Entry:
        name = PurePosixPath(path).name
        top = path.split("/")[0]
        in_year = parent is not None and top.isdigit()
        now = clock.now()

        return Entry(
            source_id=source.id,
            # The folder of a year is listed in the dataset around it.
            dataset_id=self.dataset(source, top if in_year else "").id,
            parent_id=parent.id if parent else None,
            kind=kind,
            name=name,
            relative_path=path,
            name_key=name_key(name),
            sort_key=natural_sort_key(name),
            depth=path.count("/") + 1,
            modified_at=now - timedelta(days=1),
            first_seen_at=now,
            last_seen_generation=1,
        )

    def _add[Row: Base](self, row: Row) -> Row:
        self.db.add(row)
        self.db.flush()

        return row
