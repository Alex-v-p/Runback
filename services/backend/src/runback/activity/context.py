"""What an event was about at that moment: its file, recording, game, playthrough, folder, year and source.

The names are those of then, and history cannot be changed, so they are saved with the event. The shape:

    {"file": {"id", "name"}, "folder": {"id", "name", "path"}, "year": {"id", "name"},
     "source": {"id", "key", "name"}, "recording": {"id", "name"}, "game": {"id", "name"},
     "playthrough": {"id", "name"}}

Only what applies is there. The path is inside its source. `record` fills this in by itself, from the
target. A decision that changes the game adds `earlier_games`, so that the change is also found with those.
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import batched
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from runback.core.db import Json
from runback.games.models import (
    CompanionLink,
    CopyCandidate,
    Game,
    GameAssignment,
    GameRule,
    Playthrough,
    Recording,
    Rendition,
)
from runback.library.models import Bookmark, Note
from runback.media.models import SavedFrame
from runback.moments.models import Moment
from runback.sources.models import ContentMatch, Dataset, Entry, Source

# One query may hold at most 65,535 parameters, and a check can be about more files than that.
MAX_IDS_AT_ONCE = 5_000

# The type and id of an event's target.
type Target = tuple[str, str]


@dataclass
class _Subject:
    """The rows a target leads to. What is not given is looked up from the others."""

    entry_id: UUID | None = None
    content_id: UUID | None = None
    recording_id: UUID | None = None
    playthrough_id: UUID | None = None
    game_id: UUID | None = None
    dataset_id: UUID | None = None
    source_id: UUID | None = None


def context_of(db: Session, target_type: str, target_id: str | None) -> Json | None:
    if target_id is None:
        return None

    return contexts_of(db, [(target_type, target_id)]).get((target_type, target_id))


def contexts_of(db: Session, targets: Iterable[Target]) -> dict[Target, Json]:
    """For many events at once, with a fixed number of queries per `MAX_IDS_AT_ONCE` of them. Targets without
    a context are left out.
    """
    contexts: dict[Target, Json] = {}

    for group in batched(dict.fromkeys(targets), MAX_IDS_AT_ONCE, strict=False):
        contexts |= _contexts_of_group(db, group)

    return contexts


def _contexts_of_group(db: Session, targets: Iterable[Target]) -> dict[Target, Json]:
    subjects = _find_subjects(db, targets)

    if not subjects:
        return {}

    db.flush()
    _add_recordings(db, subjects.values())
    _add_files(db, subjects.values())
    names = _Names(db, subjects.values())
    contexts = {target: names.describe(subject) for target, subject in subjects.items()}

    return {target: context for target, context in contexts.items() if context}


def recording_names(db: Session, recording_ids: Collection[UUID]) -> dict[UUID, str]:
    """The owner's title, or else the name of the original file."""
    names: dict[UUID, str] = {}

    for group in batched(recording_ids, MAX_IDS_AT_ONCE, strict=False):
        names |= _recording_names_of_group(db, group)

    return names


def _recording_names_of_group(db: Session, recording_ids: Collection[UUID]) -> dict[UUID, str]:
    titles = dict(
        db.execute(select(Recording.id, Recording.title).where(Recording.id.in_(recording_ids))).all()
    )
    files = dict(
        db.execute(
            select(Rendition.recording_id, Entry.name)
            .join(Entry, Entry.content_id == Rendition.content_id)
            .where(Rendition.recording_id.in_(recording_ids))
            .ext(distinct_on(Rendition.recording_id))
            .order_by(
                Rendition.recording_id,
                Rendition.role != "original",
                Entry.presence != "present",
                Entry.id,
            )
        ).all()
    )

    return {found: title or files.get(found, "Recording") for found, title in titles.items()}


# ---------------------------------------------------------------- from a target to its rows


def _find_subjects(db: Session, targets: Iterable[Target]) -> dict[Target, _Subject]:
    ids_by_type: dict[str, dict[UUID, Target]] = {}

    for target in dict.fromkeys(targets):
        target_type, target_id = target

        # Some targets, such as a question in the check-up, have a text as their id.
        try:
            ids_by_type.setdefault(target_type, {})[UUID(target_id)] = target
        except ValueError:
            continue

    subjects: dict[Target, _Subject] = {}

    for target_type, target_of in ids_by_type.items():
        for found_id, subject in _subjects_of_type(db, target_type, list(target_of)).items():
            subjects[target_of[found_id]] = subject

    return subjects


def _subjects_of_type(db: Session, target_type: str, ids: Sequence[UUID]) -> dict[UUID, _Subject]:
    """By id. The types are those that features use as the target of an event."""
    match target_type:
        case "entry":
            return {found: _Subject(entry_id=found) for found in ids}
        case "content":
            return {found: _Subject(content_id=found) for found in ids}
        case "recording":
            return {found: _Subject(recording_id=found) for found in ids}
        case "playthrough":
            return {found: _Subject(playthrough_id=found) for found in ids}
        case "game":
            return {found: _Subject(game_id=found) for found in ids}
        case "dataset":
            return {found: _Subject(dataset_id=found) for found in ids}
        case "source":
            return {found: _Subject(source_id=found) for found in ids}
        case "saved_frame":
            frames = db.scalars(select(SavedFrame).where(SavedFrame.id.in_(ids)))
            return {frame.id: _Subject(content_id=frame.content_id) for frame in frames}
        case "rendition":
            renditions = db.scalars(select(Rendition).where(Rendition.id.in_(ids)))
            return {
                item.id: _Subject(content_id=item.content_id, recording_id=item.recording_id)
                for item in renditions
            }
        case "copy_candidate":
            pairs = db.scalars(select(CopyCandidate).where(CopyCandidate.id.in_(ids)))
            return {pair.id: _Subject(content_id=pair.other_content_id) for pair in pairs}
        case "content_match":
            matches = db.scalars(select(ContentMatch).where(ContentMatch.id.in_(ids)))
            return {item.id: _Subject(entry_id=item.entry_id, content_id=item.content_id) for item in matches}
        case "companion_link":
            links = db.scalars(select(CompanionLink).where(CompanionLink.id.in_(ids)))
            return {
                link.id: _Subject(
                    entry_id=link.entry_id,
                    recording_id=link.recording_id,
                    playthrough_id=link.playthrough_id,
                    game_id=link.game_id,
                )
                for link in links
            }
        case "game_rule":
            rules = db.scalars(select(GameRule).where(GameRule.id.in_(ids)))
            return {
                rule.id: _Subject(
                    entry_id=rule.entry_id,
                    recording_id=rule.recording_id,
                    source_id=rule.source_id,
                    game_id=rule.game_id,
                )
                for rule in rules
            }
        case "note":
            notes = db.scalars(select(Note).where(Note.id.in_(ids)))
            return {
                note.id: _Subject(
                    entry_id=note.entry_id,
                    content_id=note.content_id,
                    recording_id=note.recording_id,
                    playthrough_id=note.playthrough_id,
                )
                for note in notes
            }
        case "bookmark":
            bookmarks = db.execute(
                select(Bookmark, Moment)
                .outerjoin(Moment, Moment.id == Bookmark.moment_id)
                .where(Bookmark.id.in_(ids))
            )
            return {
                bookmark.id: _Subject(
                    entry_id=bookmark.entry_id,
                    content_id=moment.content_id if moment else bookmark.content_id,
                    recording_id=moment.recording_id if moment else None,
                )
                for bookmark, moment in bookmarks
            }
        case _:
            return {}


def _add_recordings(db: Session, subjects: Collection[_Subject]) -> None:
    """The recording of a video file, and the file of a recording: that of its original."""
    entry_ids = [item.entry_id for item in subjects if item.entry_id and not item.content_id]
    contents: Mapping[UUID, UUID | None] = dict(
        db.execute(select(Entry.id, Entry.content_id).where(Entry.id.in_(entry_ids))).all()
    )

    for subject in subjects:
        if subject.entry_id is not None and subject.content_id is None:
            subject.content_id = contents.get(subject.entry_id)

    content_ids = [item.content_id for item in subjects if item.content_id]
    recording_ids = [item.recording_id for item in subjects if item.recording_id and not item.content_id]
    renditions = db.scalars(
        select(Rendition)
        .where(Rendition.content_id.in_(content_ids) | Rendition.recording_id.in_(recording_ids))
        # The original last, so that it wins below.
        .order_by(Rendition.role == "original", Rendition.id)
    ).all()
    recording_of = {item.content_id: item.recording_id for item in renditions}
    content_of = {item.recording_id: item.content_id for item in renditions}

    for subject in subjects:
        if subject.content_id is not None and subject.recording_id is None:
            subject.recording_id = recording_of.get(subject.content_id)

        # Not for a link: its file is the linked one, not that of the recording.
        if subject.recording_id is not None and subject.content_id is None and subject.entry_id is None:
            subject.content_id = content_of.get(subject.recording_id)


def _add_files(db: Session, subjects: Collection[_Subject]) -> None:
    wanted = [item.content_id for item in subjects if item.content_id and not item.entry_id]
    rows = db.execute(
        select(Entry.content_id, Entry.id)
        .where(Entry.content_id.in_(wanted), Entry.joined_into_id.is_(None))
        .ext(distinct_on(Entry.content_id))
        .order_by(Entry.content_id, Entry.presence != "present", Entry.id)
    )
    entry_of = {content_id: entry_id for content_id, entry_id in rows if content_id is not None}

    for subject in subjects:
        if subject.entry_id is None and subject.content_id is not None:
            subject.entry_id = entry_of.get(subject.content_id)


# ---------------------------------------------------------------- names


class _Names:
    """The rows behind the subjects, read once."""

    def __init__(self, db: Session, subjects: Collection[_Subject]) -> None:
        self._entries = _by_id(db, Entry, (item.entry_id for item in subjects))
        self._folders = _by_id(db, Entry, (entry.parent_id for entry in self._entries.values()))
        self._datasets = _by_id(
            db,
            Dataset,
            [
                *(item.dataset_id for item in subjects),
                *(entry.dataset_id for entry in self._entries.values()),
            ],
        )
        self._sources = _by_id(
            db,
            Source,
            [
                *(item.source_id for item in subjects),
                *(entry.source_id for entry in self._entries.values()),
                *(dataset.source_id for dataset in self._datasets.values()),
            ],
        )
        self._recordings = _by_id(db, Recording, (item.recording_id for item in subjects))
        self._recording_names = recording_names(db, list(self._recordings))
        self._playthroughs = _by_id(
            db,
            Playthrough,
            [
                *(item.playthrough_id for item in subjects),
                *(recording.playthrough_id for recording in self._recordings.values()),
            ],
        )
        # A picture or folder has a game without being a recording.
        self._assigned: Mapping[UUID, UUID | None] = dict(
            db.execute(
                select(GameAssignment.entry_id, GameAssignment.game_id).where(
                    GameAssignment.entry_id.in_(list(self._entries))
                )
            ).all()
        )
        self._games = _by_id(
            db,
            Game,
            [
                *(item.game_id for item in subjects),
                *(recording.game_id for recording in self._recordings.values()),
                *(playthrough.game_id for playthrough in self._playthroughs.values()),
                *self._assigned.values(),
            ],
        )

    def describe(self, subject: _Subject) -> Json:
        context: Json = {}
        entry = self._find(self._entries, subject.entry_id)
        dataset = self._find(self._datasets, entry.dataset_id if entry else subject.dataset_id)
        source_id = entry.source_id if entry else dataset.source_id if dataset else subject.source_id
        source = self._find(self._sources, source_id)
        recording = self._find(self._recordings, subject.recording_id)

        if entry is not None:
            folder = entry if entry.kind == "directory" else self._find(self._folders, entry.parent_id)

            if entry.kind == "file":
                context["file"] = {"id": entry.id, "name": entry.name}

            if folder is not None:
                context["folder"] = {"id": folder.id, "name": folder.name, "path": folder.relative_path}

        if dataset is not None:
            context["year"] = {"id": dataset.id, "name": dataset.display_name, "year": dataset.year}

        if source is not None:
            context["source"] = {"id": source.id, "key": source.key, "name": source.display_name}

        if recording is not None:
            context["recording"] = {"id": recording.id, "name": self._recording_names[recording.id]}

        playthrough = self._find(
            self._playthroughs, subject.playthrough_id or (recording.playthrough_id if recording else None)
        )

        if playthrough is not None:
            context["playthrough"] = {"id": playthrough.id, "name": playthrough.title}

        game_id = (
            subject.game_id
            or (recording.game_id if recording else None)
            or (playthrough.game_id if playthrough else None)
            or (self._assigned.get(entry.id) if entry else None)
        )
        game = self._find(self._games, game_id)

        if game is not None:
            context["game"] = {"id": game.id, "name": game.title}

        return context

    @staticmethod
    def _find[Row](rows: Mapping[UUID, Row], row_id: UUID | None) -> Row | None:
        return None if row_id is None else rows.get(row_id)


def _by_id(db: Session, model: Any, ids: Iterable[UUID | None]) -> dict[UUID, Any]:
    wanted = {item for item in ids if item is not None}

    if not wanted:
        return {}

    return {row.id: row for row in db.scalars(select(model).where(model.id.in_(wanted)))}
