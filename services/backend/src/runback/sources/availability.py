"""The state of a file, the order of its states, and whether it may be read now.

Every list and page asks here, so that a file has one label everywhere. States are derived on reading:
nothing in this module writes to the database or to a source.

`file_states` answers from what the last check saw and never touches a source. `may_read` also looks at
the real file, within a time limit.
"""

import logging
import threading
import time
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from runback.core.errors import NotFound
from runback.documents.models import DocumentInfo, DocumentReading, ImageInfo
from runback.documents.service import UNPARSED_IMAGE_CODES
from runback.media.models import MediaProbe
from runback.sources.contracts import FileSource, FileSourceError
from runback.sources.entries import real_path
from runback.sources.models import ContentMatch, Dataset, Entry, EntryContent, Source, VersionAnswer
from runback.sources.owner_data import versions_with_work_left
from runback.sources.questions import lost_entries, open_question, unread_paths
from runback.sources.service import (
    FolderMarks,
    file_source,
    folder_marks,
    is_left_out,
    refusing_folders_above,
    was_replaced,
)

logger = logging.getLogger(__name__)

# The web app's names (core/availability/states.ts), in snake_case.
FileStateName = Literal[
    "source_removed",
    "left_out",
    "not_allowed",
    "cant_be_reached",
    "no_longer_in_folder",
    "not_checked_yet",
    "file_changed",
    "still_recording",
    "not_ready",
    "couldnt_be_read",
    "locked",
    "cant_open_here",
    "after_end",
    "in_damaged_part",
    "damaged_ending",
    "perhaps_moved",
    "hidden",
]

# Rule 23, the same as `FILE_STATE_ORDER` of the web app: the first that applies is the one label.
FILE_STATE_ORDER: tuple[FileStateName, ...] = (
    "source_removed",
    "left_out",
    "not_allowed",
    "cant_be_reached",
    "no_longer_in_folder",
    "not_checked_yet",
    "file_changed",
    "still_recording",
    "not_ready",
    "couldnt_be_read",
    "locked",
    "cant_open_here",
    "after_end",
    "in_damaged_part",
    "damaged_ending",
    "perhaps_moved",
    "hidden",
)

# The owner's own choice. Nothing is played or downloaded, also not from another folder.
SWITCHED_OFF: frozenset[FileStateName] = frozenset({"source_removed", "left_out"})
# The place has a problem, so the same bytes in another folder can stand in (rule 41).
AWAY: frozenset[FileStateName] = frozenset({"not_allowed", "cant_be_reached", "no_longer_in_folder"})

NO_DOWNLOAD: frozenset[FileStateName] = SWITCHED_OFF | AWAY | {"not_checked_yet", "still_recording"}
NO_PLAY: frozenset[FileStateName] = NO_DOWNLOAD | {"not_ready", "couldnt_be_read", "cant_open_here"}

# `looked_at`: the new bytes are known and the owner's work is still on the earlier version.
Change = Literal["looked_at", "not_looked_at"]

READABLE_MEDIA_KINDS = ("video", "image", "pdf")

# How long the real file gets to answer. A share that hangs would otherwise hold the request forever.
READ_CHECK_SECONDS = 5.0
# Of that, what is kept back for each copy while the file itself is looked at. A healthy one answers at once.
SECONDS_KEPT_PER_COPY = 0.5


def in_order(states: Iterable[FileStateName]) -> tuple[FileStateName, ...]:
    """All that apply, the one label first. For callers that add states of their own, like `after_end`."""
    applying = set(states)

    return tuple(state for state in FILE_STATE_ORDER if state in applying)


@dataclass(frozen=True)
class SameFile:
    """Another place that holds exactly the same bytes and can be read."""

    entry_id: UUID
    source_id: UUID
    source_name: str
    # Relative to the source, '' at its top.
    folder: str


@dataclass(frozen=True)
class FileStatus:
    # The record that stays. Differs from the number asked for after "Yes, it moved".
    entry_id: UUID
    states: tuple[FileStateName, ...]
    change: Change | None = None
    # Its year looks different from before and the owner has not said yet what is true.
    waits_for_confirmation: bool = False
    missing_since: datetime | None = None
    # Other places the same bytes can be read from, the best first. Only looked for while the file
    # itself is away.
    copies: tuple[SameFile, ...] = ()

    @property
    def label(self) -> FileStateName | None:
        return self.states[0] if self.states else None

    @property
    def same_file(self) -> SameFile | None:
        """Where it is played and downloaded from instead. The label stays that of the file itself."""
        applying = set(self.states)

        if not applying & AWAY or applying & SWITCHED_OFF or not self.copies:
            return None

        return self.copies[0]

    @property
    def is_change_unsettled(self) -> bool:
        """Other bytes that nobody may see yet: not looked at, or in a year that waits."""
        is_changed = "file_changed" in self.states

        return is_changed and (self.change == "not_looked_at" or self.waits_for_confirmation)

    @property
    def can_play(self) -> bool:
        return self._works_without(NO_PLAY)

    @property
    def can_download(self) -> bool:
        return self._works_without(NO_DOWNLOAD)

    def _works_without(self, blockers: frozenset[FileStateName]) -> bool:
        if self.same_file is not None:
            blockers = blockers - AWAY

        return not (blockers & set(self.states)) and not self.is_change_unsettled


class SameFileOut(BaseModel):
    entry_id: UUID
    source_id: UUID
    source_name: str
    folder: str = Field(description="Relative to the source, empty at its top.")


class FileStateOut(BaseModel):
    """What a file answer says about the state of the file."""

    states: list[FileStateName] = Field(description="All that apply, the one label first.")
    change: Change | None
    waits_for_confirmation: bool
    missing_since: datetime | None
    same_file: SameFileOut | None = Field(description="Played and downloaded from here instead.")
    can_play: bool
    can_download: bool

    @classmethod
    def of(cls, status: FileStatus) -> Self:
        same_file = status.same_file

        return cls(
            states=list(status.states),
            change=status.change,
            waits_for_confirmation=status.waits_for_confirmation,
            missing_since=status.missing_since,
            same_file=None if same_file is None else SameFileOut.model_validate(vars(same_file)),
            can_play=status.can_play,
            can_download=status.can_download,
        )


# ---------------------------------------------------------------- joined files


def kept_entry_ids(db: Session, entry_ids: Collection[UUID]) -> dict[UUID, UUID]:
    """For each number that exists, the number of the record that stays.

    Every read by file number goes through here, so that an address survives a join.
    """
    joined_into: dict[UUID, UUID | None] = {}
    wanted = set(entry_ids)

    while wanted:
        rows = db.execute(select(Entry.id, Entry.joined_into_id).where(Entry.id.in_(wanted))).all()
        joined_into.update({row.id: row.joined_into_id for row in rows})
        wanted = {row.joined_into_id for row in rows if row.joined_into_id} - joined_into.keys()

    kept: dict[UUID, UUID] = {}

    for entry_id in entry_ids:
        if entry_id not in joined_into:
            continue

        current = entry_id
        seen = {current}

        while (next_id := joined_into.get(current)) is not None and next_id not in seen:
            current = next_id
            seen.add(current)

        kept[entry_id] = current

    return kept


def kept_entry_id(db: Session, entry_id: UUID) -> UUID:
    """The number that stays. An unknown number comes back as it is, for the caller to refuse."""
    return kept_entry_ids(db, [entry_id]).get(entry_id, entry_id)


# ---------------------------------------------------------------- state and order


def file_states(db: Session, entry_ids: Collection[UUID]) -> dict[UUID, FileStatus]:
    """The state of each file or folder, by the number asked for. Unknown numbers are left out."""
    return _file_states(db, entry_ids, every_copy=False)


def _file_states(db: Session, entry_ids: Collection[UUID], *, every_copy: bool) -> dict[UUID, FileStatus]:
    kept = kept_entry_ids(db, entry_ids)

    if not kept:
        return {}

    facts = _load_facts(db, set(kept.values()), every_copy=every_copy)
    statuses = {entry_id: _status_of(facts, facts.places[entry_id]) for entry_id in set(kept.values())}

    return {requested: statuses[entry_id] for requested, entry_id in kept.items()}


def file_status(db: Session, entry_id: UUID) -> FileStatus:
    statuses = file_states(db, [entry_id])

    if entry_id not in statuses:
        raise NotFound("This file does not exist.", code="file_not_found")

    return statuses[entry_id]


@dataclass(frozen=True)
class _Place:
    entry: Entry
    source: Source
    # For a year folder: the dataset it is the root of, whose health counts.
    dataset: Dataset


@dataclass(frozen=True)
class _Question:
    """The open question about a year. Nothing of such a year is saved until the owner answers."""

    lost: frozenset[UUID]
    # Those that are there with other bytes. Empty while the check does not keep them apart.
    changed: frozenset[UUID]
    # Every known entry that the check did not see as it was: `lost`, and those that moved or were never
    # identified. None while the check does not keep it, and then nothing is proven to be there.
    displaced: frozenset[UUID] | None
    # What the check could not read, relative to the source; "this folder" for all of it.
    unread: tuple[str, ...]

    def is_in_doubt(self, entry: Entry) -> bool:
        """Whether the file may not be there."""
        if entry.id in self.changed:
            return False

        if self.displaced is None or entry.id in self.displaced | self.lost:
            return True

        path = entry.relative_path

        return any(
            unread == "this folder" or path == unread or path.startswith(f"{unread}/")
            for unread in self.unread
        )


@dataclass
class _Facts:
    places: dict[UUID, _Place]
    # Places that can stand in for the same bytes, by content.
    others: dict[UUID, tuple[SameFile, ...]]
    marks: FolderMarks
    questions: dict[UUID, _Question | None]
    probes: dict[UUID, MediaProbe]
    images: dict[UUID, ImageInfo]
    documents: dict[UUID, DocumentInfo]
    failed_readings: set[tuple[UUID, str]]
    # Entries that held other bytes before, and those of them with the owner's work still there.
    replaced: set[UUID]
    marks_left: set[UUID]
    moved_here: set[UUID]


def _status_of(facts: _Facts, place: _Place) -> FileStatus:
    entry = place.entry
    states, question = _place_states(facts, place)
    change: Change | None = None
    waits = question is not None and (entry.id in question.changed or question.is_in_doubt(entry))

    if entry.hidden_at is not None:
        states.add("hidden")

    if entry.kind == "file":
        states |= _content_states(facts, entry)

        if entry.id in facts.moved_here:
            states.add("perhaps_moved")

        change = _change_of(facts, entry)

        if change is not None or (question is not None and entry.id in question.changed):
            states.add("file_changed")

    status = FileStatus(
        entry_id=entry.id,
        states=in_order(states),
        change=change,
        waits_for_confirmation=waits,
        missing_since=entry.missing_since if entry.presence == "missing" else None,
    )

    if entry.content_id not in facts.others:
        return status

    copies = tuple(copy for copy in facts.others[entry.content_id] if copy.entry_id != entry.id)

    return replace(status, copies=copies)


def _place_states(facts: _Facts, place: _Place) -> tuple[set[FileStateName], _Question | None]:
    """What holds because of where the file is. Also returns the open question of its year."""
    entry, source, dataset = place.entry, place.source, place.dataset
    states: set[FileStateName] = set()
    question: _Question | None = None
    healths = {source.health, dataset.health}

    if source.removed_at is not None:
        states.add("source_removed")

    if is_left_out(entry, dataset, facts.marks):
        states.add("left_out")

    above = refusing_folders_above(entry, dataset)

    if "denied" in healths or entry.access == "denied" or facts.marks.denied.intersection(above):
        states.add("not_allowed")

    # Below a folder that can't be read nobody knows what is there.
    is_unreadable_folder = entry.kind == "directory" and entry.access == "unreadable"

    if is_unreadable_folder or facts.marks.unreadable.intersection(above):
        states.add("cant_be_reached")

    if not source.enabled or "offline" in healths or source.health == "unverified":
        states.add("cant_be_reached")
    elif dataset.health == "unverified":
        question = facts.questions.get(dataset.id)

        # Without a question nobody knows what is there.
        if question is None or question.is_in_doubt(entry):
            states.add("cant_be_reached")
    elif dataset.health == "unknown":
        states.add("not_checked_yet")

    # Only a complete check sets this, so it stays true when the place goes away.
    if entry.presence == "missing":
        states.add("no_longer_in_folder")

    return states, question


def _content_states(facts: _Facts, entry: Entry) -> set[FileStateName]:
    """What holds because of the file itself."""
    if entry.stability == "growing":
        return {"still_recording"}

    if entry.access == "unreadable":
        return {"couldnt_be_read"}

    if entry.media_kind not in READABLE_MEDIA_KINDS:
        return {"cant_open_here"}

    content_id = entry.content_id

    if content_id is None:
        # A replaced file that was not looked at yet says so instead.
        return set() if entry.id in facts.replaced else {"not_ready"}

    if entry.media_kind == "video":
        probe = facts.probes.get(content_id)

        if probe is None or probe.state == "pending":
            return {"not_ready"}

        if probe.state == "failed":
            return {"couldnt_be_read"}

        return {"damaged_ending"} if probe.state == "partial" else set()

    found = facts.images if entry.media_kind == "image" else facts.documents
    read = found.get(content_id)

    if read is None:
        has_failed = (content_id, entry.media_kind) in facts.failed_readings

        return {"couldnt_be_read"} if has_failed else {"not_ready"}

    if read.state == "ok":
        return set()

    # Too large to read is not damaged: the browser may still show it (rule 28).
    if entry.media_kind == "image" and read.error_code in UNPARSED_IMAGE_CODES:
        return set()

    return {"locked"} if read.state == "locked" else {"couldnt_be_read"}


def _change_of(facts: _Facts, entry: Entry) -> Change | None:
    if entry.id not in facts.replaced:
        return None

    if entry.content_id is None:
        # A file that is still growing has no bytes to look at yet.
        return None if entry.stability == "growing" else "not_looked_at"

    return "looked_at" if entry.id in facts.marks_left else None


def _copies_of_contents(facts: _Facts, content_ids: set[UUID], places: list[_Place]) -> None:
    """For each content, the places that can stand in. Each place is judged once."""
    found: dict[UUID, list[_Place]] = defaultdict(list)

    for place in places:
        if _can_stand_in(facts, place):
            assert place.entry.content_id is not None
            found[place.entry.content_id].append(place)

    for content_id in content_ids:
        best_first = sorted(
            found[content_id], key=lambda place: (place.entry.hidden_at is not None, place.entry.id)
        )
        facts.others[content_id] = tuple(
            SameFile(
                entry_id=place.entry.id,
                source_id=place.source.id,
                source_name=place.source.display_name,
                folder=place.entry.relative_path.rpartition("/")[0],
            )
            for place in best_first
        )


def _can_stand_in(facts: _Facts, place: _Place) -> bool:
    """By its place and by the file itself: it must be certain to hold these bytes and to be readable."""
    entry = place.entry

    if entry.access != "ok" or entry.stability == "growing":
        return False

    states, question = _place_states(facts, place)

    if question is not None and entry.id in question.lost | question.changed:
        return False

    return not states & NO_DOWNLOAD


def _load_facts(db: Session, entry_ids: set[UUID], *, every_copy: bool) -> _Facts:
    places = {place.entry.id: place for place in _load_places(db, Entry.id.in_(entry_ids))}
    entries = [place.entry for place in places.values()]
    content_ids = {entry.content_id for entry in entries if entry.content_id is not None}
    replaced = _load_replaced(db, entries)

    facts = _Facts(
        places=places,
        others={},
        marks=folder_marks(db),
        questions=_load_questions(db, places.values()),
        probes={row.content_id: row for row in _rows_of(db, MediaProbe, content_ids)},
        images={row.content_id: row for row in _rows_of(db, ImageInfo, content_ids)},
        documents={row.content_id: row for row in _rows_of(db, DocumentInfo, content_ids)},
        failed_readings={
            (row.content_id, row.kind)
            for row in _rows_of(db, DocumentReading, content_ids)
            # A source that was away says nothing about the file.
            if row.state == "failed" and not (row.error_code or "").startswith("file_")
        },
        replaced=set(replaced),
        marks_left=_load_marks_left(db, places, replaced),
        moved_here=set(
            db.scalars(
                select(ContentMatch.other_entry_id).where(
                    ContentMatch.other_entry_id.in_(entry_ids),
                    ContentMatch.reason == "possible_move",
                    ContentMatch.state == "suggested",
                )
            )
        ),
    )
    _load_copies(db, facts, every_copy=every_copy)

    return facts


def _load_copies(db: Session, facts: _Facts, *, every_copy: bool) -> None:
    """Only for files that are away, so that a healthy page loads none."""
    wanted = {
        place.entry.content_id
        for place in facts.places.values()
        if place.entry.content_id is not None
        # Empty files are all alike.
        and place.entry.size_bytes != 0
        and (every_copy or _place_states(facts, place)[0] & AWAY)
    }

    if not wanted:
        return

    places = _load_places(
        db,
        Entry.content_id.in_(wanted),
        Entry.presence == "present",
        Entry.joined_into_id.is_(None),
        Entry.set_aside_at.is_(None),
    )
    facts.questions.update(_load_questions(db, places))
    _copies_of_contents(facts, wanted, places)


def _load_questions(db: Session, places: Iterable[_Place]) -> dict[UUID, _Question | None]:
    waiting = {place.dataset.id for place in places if place.dataset.health == "unverified"}

    return {dataset_id: _load_question(db, dataset_id) for dataset_id in waiting}


def _load_places(db: Session, *conditions: object) -> list[_Place]:
    rows = db.execute(
        select(Entry, Source, Dataset)
        .join(Source, Source.id == Entry.source_id)
        .join(Dataset, Dataset.id == Entry.dataset_id)
        .where(*conditions)  # type: ignore[arg-type]
    ).all()
    folders = [(entry.source_id, entry.relative_path) for entry, _, _ in rows if entry.kind == "directory"]
    own_datasets: dict[tuple[UUID, str], Dataset] = {}

    if folders:
        found = db.scalars(
            select(Dataset).where(tuple_(Dataset.source_id, Dataset.relative_path).in_(folders))
        )
        own_datasets = {(dataset.source_id, dataset.relative_path): dataset for dataset in found}

    return [
        _Place(entry, source, own_datasets.get((entry.source_id, entry.relative_path), dataset))
        for entry, source, dataset in rows
    ]


def _rows_of[Row: (MediaProbe, ImageInfo, DocumentInfo, DocumentReading)](
    db: Session, model: type[Row], content_ids: set[UUID]
) -> list[Row]:
    if not content_ids:
        return []

    return list(db.scalars(select(model).where(model.content_id.in_(content_ids))))


def _load_question(db: Session, dataset_id: UUID) -> _Question | None:
    run = open_question(db, dataset_id)

    if run is None:
        return None

    # BE4a: "changed" and "displaced" are not stored yet.
    detail = run.detail or {}
    displaced = detail.get("displaced")

    return _Question(
        lost=lost_entries(run),
        changed=frozenset(UUID(entry_id) for entry_id in detail.get("changed", ())),
        displaced=None if displaced is None else frozenset(UUID(entry_id) for entry_id in displaced),
        unread=tuple(unread_paths(run)),
    )


def _load_replaced(db: Session, entries: list[Entry]) -> dict[UUID, list[UUID]]:
    """By entry, the earlier contents it held that differ from what it holds now."""
    current = {entry.id: entry.content_id for entry in entries if entry.kind == "file"}
    rows = db.execute(
        select(EntryContent.entry_id, EntryContent.content_id)
        .where(EntryContent.entry_id.in_(current), EntryContent.valid_to.is_not(None))
        .distinct()
    )
    replaced: dict[UUID, list[UUID]] = defaultdict(list)

    for entry_id, content_id in rows:
        if content_id != current[entry_id]:
            replaced[entry_id].append(content_id)

    return replaced


def _load_marks_left(db: Session, places: dict[UUID, _Place], replaced: dict[UUID, list[UUID]]) -> set[UUID]:
    """The entries with work of the owner on an earlier version that they gave no answer about."""
    if not replaced:
        return set()

    answered = {
        (row.entry_id, row.content_id)
        for row in db.execute(
            select(VersionAnswer.entry_id, VersionAnswer.content_id).where(
                VersionAnswer.entry_id.in_(replaced)
            )
        )
    }
    open_versions: dict[UUID, list[tuple[UUID, UUID]]] = {}

    for entry_id, content_ids in replaced.items():
        current = places[entry_id].entry.content_id

        if current is not None:
            open_versions[entry_id] = [
                (content_id, current) for content_id in content_ids if (entry_id, content_id) not in answered
            ]

    with_work = versions_with_work_left(db, {pair for pairs in open_versions.values() for pair in pairs})

    return {entry_id for entry_id, pairs in open_versions.items() if with_work.intersection(pairs)}


# ---------------------------------------------------------------- may this file be read now


@dataclass(frozen=True)
class ReadAnswer:
    may_read: bool
    # The record that stays.
    entry_id: UUID
    content_id: UUID | None
    # Where to read it from: the file itself, or a place with the same bytes.
    from_entry_id: UUID | None = None
    # Why not, as the state of the file itself.
    reason: FileStateName | None = None
    change: Change | None = None
    waits_for_confirmation: bool = False


def may_read(db: Session, entry_id: UUID) -> ReadAnswer:
    """Whether the bytes can be read right now. Download asks this before anything else.

    A place that is known to be away is not touched. Everything else is looked at on the real file, and
    all looks together take no longer than `READ_CHECK_SECONDS`.

    Ends the transaction of `db` before it waits, so that a slow share holds no database connection.
    Call it before any change, and ask `db` nothing afterwards.
    """
    # Every copy: the file may turn out to be gone on the real share.
    statuses = _file_states(db, [entry_id], every_copy=True)
    status = statuses.get(entry_id)
    entry = None if status is None else db.get_one(Entry, status.entry_id)

    if status is None or entry is None or entry.kind != "file":
        raise NotFound("This file does not exist.", code="file_not_found")

    refusal = ReadAnswer(
        may_read=False,
        entry_id=entry.id,
        content_id=entry.content_id,
        change=status.change,
        waits_for_confirmation=status.waits_for_confirmation,
    )
    applying = set(status.states)
    blockers = in_order(applying & (NO_DOWNLOAD - AWAY))

    if status.is_change_unsettled:
        blockers = in_order([*blockers, "file_changed"])

    if blockers:
        return replace(refusal, reason=blockers[0])

    away = in_order(applying & AWAY)
    candidates = [copy.entry_id for copy in status.copies]

    if not away:
        candidates.insert(0, entry.id)

    looks = _prepare_looks(db, candidates)
    db.commit()

    reason = away[0] if away else None
    change = status.change
    until = time.monotonic() + READ_CHECK_SECONDS

    for position, look in enumerate(looks):
        # The file comes first and gets most of the time: a sleeping disk needs a while. Every look still
        # to come keeps a little, so that a file that hangs leaves time for its copy.
        left = max(until - time.monotonic(), 0)
        later = len(looks) - position - 1
        seconds = max(left - later * SECONDS_KEPT_PER_COPY, left / (later + 1))
        problem = _within_time_limit(look.root_path, look.check, seconds)

        if problem is None:
            return replace(refusal, may_read=True, from_entry_id=look.entry_id)

        is_own_file = look.entry_id == refusal.entry_id

        # Other bytes at the same path are not stood in for: rule 41 names only away, refused and gone.
        if is_own_file and problem == "file_changed":
            return replace(refusal, reason=problem, change="not_looked_at")

        # The first problem met is that of the file itself.
        if reason is None:
            reason = problem

    return replace(refusal, reason=reason, change=change)


@dataclass(frozen=True)
class _Look:
    """One look at a real file, with all it needs, so that it never touches the database."""

    entry_id: UUID
    # The source it is on: a share that hangs, hangs as a whole.
    root_path: str
    check: Callable[[], FileStateName | None]


def _prepare_looks(db: Session, entry_ids: list[UUID]) -> list[_Look]:
    rows = db.execute(
        select(Entry, Source).join(Source, Source.id == Entry.source_id).where(Entry.id.in_(entry_ids))
    )
    found = {entry.id: (entry, source) for entry, source in rows}

    return [_look_at(*found[entry_id]) for entry_id in entry_ids]


def _look_at(entry: Entry, source: Source) -> _Look:
    files = file_source(source)
    path = real_path(entry)
    size_bytes, modified_at = entry.size_bytes, entry.modified_at

    def check() -> FileStateName | None:
        return _check_file(files, path, size_bytes, modified_at)

    return _Look(entry.id, source.root_path, check)


def _check_file(
    files: FileSource, path: str, size_bytes: int | None, modified_at: datetime | None
) -> FileStateName | None:
    try:
        facts = files.stat(path)

        with files.open(path) as file:
            file.read(1)
    except FileSourceError as error:
        if error.code in ("denied", "unsafe"):
            return "not_allowed"

        # Never "gone": a mount that is away, or another disk in its place, makes every file seem
        # deleted. Only a complete check may say so.
        return "cant_be_reached"

    if was_replaced(facts, size_bytes, modified_at):
        return "file_changed"

    return None


@dataclass
class _Running:
    """The one look that a source may have at a time."""

    overdue_at: float
    done: threading.Event = field(default_factory=threading.Event)
    answer: FileStateName | None = "cant_be_reached"


_checks_lock = threading.Lock()
# By source: the latest look, running or done.
_checks: dict[str, _Running] = {}


def _within_time_limit(
    root_path: str, check: Callable[[], FileStateName | None], seconds: float
) -> FileStateName | None:
    """A call to a share that hangs can't be interrupted, so it runs in a thread that may be left behind.

    A source never has more than one such thread, and none takes anything from another source.
    """
    until = time.monotonic() + seconds

    while True:
        with _checks_lock:
            running = _checks.get(root_path)

            if running is None or running.done.is_set():
                mine = _Running(overdue_at=time.monotonic() + READ_CHECK_SECONDS)
                _checks[root_path] = mine
                _start(mine, check)
                break

        now = time.monotonic()

        # A look that has had its time and still runs is hanging: nobody waits for it.
        if now >= min(until, running.overdue_at):
            return "cant_be_reached"

        running.done.wait(min(until, running.overdue_at) - now)

    if not mine.done.wait(max(until - time.monotonic(), 0)):
        return "cant_be_reached"

    return mine.answer


def _start(running: _Running, check: Callable[[], FileStateName | None]) -> None:
    def run() -> None:
        try:
            running.answer = check()
        except Exception as error:
            # Only the kind: the message may hold a path of the NAS.
            logger.warning("A check whether a file can be read failed: %s", type(error).__name__)
        finally:
            running.done.set()

    threading.Thread(target=run, name="read-check", daemon=True).start()
