"""Builds libraries of files that only exist in the database, as the scanner would leave them."""

from collections.abc import Sequence
from pathlib import PurePosixPath
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.activity import undo as activity_undo
from runback.activity.models import ActivityEvent
from runback.activity.service import OWNER
from runback.core import clock
from runback.core.enums import MediaKind
from runback.core.errors import Conflict
from runback.core.names import name_key, natural_sort_key
from runback.games import service as _service  # noqa: F401  registers the undo handlers
from runback.games.models import CopyCandidate, Game, GameAssignment, Recording, Rendition
from runback.games.refresh import RefreshResult, refresh_library
from runback.media.models import MediaProbe
from runback.sources.models import Content, Dataset, Entry, EntryContent, Source

KINDS: dict[str, MediaKind] = {
    ".mp4": "video",
    ".mkv": "video",
    ".png": "image",
    ".jpg": "image",
    ".pdf": "pdf",
}


class Library:
    """One source is one share root. A first folder that is a year becomes a dataset of its own."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self._sources: dict[str, Source] = {}
        self._datasets: dict[tuple[str, str], Dataset] = {}
        self._folders: dict[tuple[str, str], Entry] = {}
        self._made = 0

    # -------------------------------------------------------- files

    def source(self, name: str) -> Source:
        if name not in self._sources:
            source = Source(key=name, display_name=name, root_path=name, origin="demo", health="healthy")
            self.db.add(source)
            self.db.flush()
            self._sources[name] = source

        return self._sources[name]

    def dataset(self, source_name: str, path: str) -> Dataset:
        """The dataset that holds `path`."""
        first = path.split("/")[0]
        year = first if first.isdecimal() and len(first) == 4 else ""
        key = (source_name, year)

        if key not in self._datasets:
            dataset = Dataset(
                source_id=self.source(source_name).id,
                relative_path=year,
                display_name=year or source_name,
                year=int(year) if year else None,
                health="healthy",
            )
            self.db.add(dataset)
            self.db.flush()
            self._datasets[key] = dataset

        return self._datasets[key]

    def folder(self, path: str, source: str = "Recordings") -> Entry:
        key = (source, path)

        if key not in self._folders:
            parent = path.rpartition("/")[0]
            parent_id = self.folder(parent, source).id if parent else None
            self._folders[key] = self._entry(source, path, "directory", None, None, parent_id)

        return self._folders[key]

    def file(
        self,
        path: str,
        *,
        seconds: float | None = None,
        source: str = "Recordings",
        bytes_of: Entry | None = None,
    ) -> Entry:
        """`bytes_of`: an exact duplicate of that file."""
        parent = path.rpartition("/")[0]
        parent_id = self.folder(parent, source).id if parent else None
        kind = KINDS.get(PurePosixPath(path).suffix, "other")
        content_id = bytes_of.content_id if bytes_of else self.content(kind, seconds)
        entry = self._entry(source, path, "file", kind, content_id, parent_id)
        assert content_id is not None
        self.db.add(EntryContent(entry_id=entry.id, content_id=content_id, reason="first_seen"))
        self.db.flush()

        return entry

    def content(self, kind: MediaKind, seconds: float | None = None) -> UUID:
        self._made += 1
        content = Content(
            media_kind=kind, size_bytes=1000, fingerprint=f"test-{self._made}", fingerprint_kind="full"
        )
        self.db.add(content)
        self.db.flush()

        if kind == "video":
            duration_ms = None if seconds is None else round(seconds * 1000)
            self.db.add(MediaProbe(content_id=content.id, state="ok", duration_ms=duration_ms))
            self.db.flush()

        return content.id

    def replace_bytes(self, entry: Entry, seconds: float) -> None:
        for held in self.db.scalars(select(EntryContent).where(EntryContent.entry_id == entry.id)):
            held.valid_to = clock.now()

        entry.content_id = self.content("video", seconds)
        self.db.add(EntryContent(entry_id=entry.id, content_id=entry.content_id, reason="replaced"))
        self.db.flush()

    def _entry(
        self,
        source: str,
        path: str,
        kind: str,
        media_kind: MediaKind | None,
        content_id: UUID | None,
        parent_id: UUID | None,
    ) -> Entry:
        name = path.rpartition("/")[2]
        entry = Entry(
            source_id=self.source(source).id,
            dataset_id=self.dataset(source, path).id,
            parent_id=parent_id,
            kind=kind,
            name=name,
            relative_path=path,
            name_key=name_key(name),
            sort_key=natural_sort_key(name),
            depth=path.count("/") + 1,
            media_kind=media_kind,
            content_id=content_id,
            last_seen_generation=1,
        )
        self.db.add(entry)
        self.db.flush()

        return entry

    # -------------------------------------------------------- results

    def refresh(self) -> RefreshResult:
        return refresh_library(self.db)

    def recording(self, entry: Entry) -> Recording:
        """The recording that shows this file now."""
        return self.db.scalars(
            select(Recording)
            .join(Rendition, Rendition.recording_id == Recording.id)
            .where(Rendition.content_id == entry.content_id)
        ).one()

    def assignment(self, entry: Entry) -> GameAssignment:
        return self.db.get_one(GameAssignment, entry.id, populate_existing=True)

    def title(self, entry: Entry) -> str | None:
        """The game of the file, or None."""
        assignment = self.db.get(GameAssignment, entry.id, populate_existing=True)

        return self._title(assignment.game_id if assignment else None)

    def recording_title(self, entry: Entry) -> str | None:
        return self._title(self.recording(entry).game_id)

    def candidates(self, entry: Entry) -> list[str]:
        """Titles of possible games, best first."""
        evidence = self.recording(entry).game_evidence or {}

        return [candidate["title"] for candidate in evidence["candidates"]]

    def game(self, title: str) -> Game:
        return self.db.scalars(
            select(Game).where(Game.title == title, Game.merged_into_id.is_(None), Game.removed_at.is_(None))
        ).one()

    def pairs(self, state: str = "suggested", relation: str = "same_timeline") -> set[tuple[str, str]]:
        """(path of the original, path of the copy)."""
        paths = {
            entry.content_id: entry.relative_path
            for entry in self.db.scalars(select(Entry).where(Entry.kind == "file"))
        }
        candidates = self.db.scalars(
            select(CopyCandidate).where(CopyCandidate.state == state, CopyCandidate.relation == relation)
        )

        return {(paths[item.content_id], paths[item.other_content_id]) for item in candidates}

    def candidate_ids(self, state: str = "suggested") -> Sequence[UUID]:
        return self.db.scalars(
            select(CopyCandidate.id).where(CopyCandidate.state == state).order_by(CopyCandidate.id)
        ).all()

    def _title(self, game_id: UUID | None) -> str | None:
        return None if game_id is None else self.db.get_one(Game, game_id).title


class CannotUndo(Exception):
    pass


def undo(db: Session, event_id: UUID) -> ActivityEvent:
    """Reverses a decision through the history, as the owner does."""
    try:
        compensation = activity_undo.undo(db, event_id, actor=OWNER, source="test")
        # Works out what follows, as the commit of a request does.
        db.commit()
    except Conflict as error:
        raise CannotUndo(error.code) from error

    return compensation


def not_back(db: Session, event_id: UUID) -> int | None:
    """Undoes it, and returns how many recordings are not back according to the history."""
    return activity_undo.recordings_not_back(undo(db, event_id))


def refused_undo(db: Session, event_id: UUID) -> str:
    """Tries an undo that has to be refused, and returns the code."""
    return refusal(db, event_id).code


def refusal(db: Session, event_id: UUID) -> Conflict:
    """The refusal of an undo, with its text. Nothing before it is lost."""
    db.commit()

    try:
        undo(db, event_id)
    except CannotUndo as error:
        db.rollback()
        assert isinstance(error.__cause__, Conflict)
        return error.__cause__

    raise AssertionError("This undo was not refused.")
