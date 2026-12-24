"""The state of a file, the order of its states, and whether it may be read now.

Every list and page asks here, so that a file has one label everywhere. States are derived on reading:
nothing in this module writes to the database or to a source.

`file_states` answers from what the last check saw and never touches a source. `may_read` also looks at
the real file, within a time limit.
"""

import logging
import threading
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from runback.core.errors import NotFound
from runback.documents.models import DocumentInfo, DocumentReading, ImageInfo
from runback.media.models import MediaProbe
from runback.sources.contracts import FileSource, FileSourceError
from runback.sources.entries import real_path
from runback.sources.models import ContentMatch, Dataset, Entry, EntryContent, Source, VersionAnswer
from runback.sources.owner_data import left_on
from runback.sources.questions import lost_entries, open_question
from runback.sources.service import file_source, was_replaced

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
# Checks that may wait for a share at once. Above this a file counts as away.
MAX_WAITING_CHECKS = 16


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
    # Every other place the same bytes can be read from, the best first.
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
    kept = kept_entry_ids(db, entry_ids)

    if not kept:
        return {}

    facts = _load_facts(db, set(kept.values()))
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
    """The open question about a year: what a check did not find as it was."""

    lost: frozenset[UUID]
    # Those of `lost` that are there with other bytes. Empty while the check does not keep them apart,
    # and then they count as away.
    changed: frozenset[UUID]


@dataclass
class _Facts:
    places: dict[UUID, _Place]
    # Places of the same bytes, by content.
    others: dict[UUID, list[_Place]]
    # Keys of `(source_id, relative_path)`.
    left_out_folders: set[tuple[UUID, str]]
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
    waits = question is not None and entry.id in question.lost

    if entry.hidden_at is not None:
        states.add("hidden")

    if entry.kind == "file":
        states |= _content_states(facts, entry)

        if entry.id in facts.moved_here:
            states.add("perhaps_moved")

        change = _change_of(facts, entry)

        if change is not None or (waits and question is not None and entry.id in question.changed):
            states.add("file_changed")

    status = FileStatus(
        entry_id=entry.id,
        states=in_order(states),
        change=change,
        waits_for_confirmation=waits,
        missing_since=entry.missing_since if entry.presence == "missing" else None,
    )

    if entry.content_id is None:
        return status

    return replace(status, copies=_copies_of(facts, entry))


def _place_states(facts: _Facts, place: _Place) -> tuple[set[FileStateName], _Question | None]:
    """What holds because of where the file is. Also returns the open question of its year."""
    entry, source, dataset = place.entry, place.source, place.dataset
    states: set[FileStateName] = set()
    question: _Question | None = None
    healths = {source.health, dataset.health}

    if source.removed_at is not None:
        states.add("source_removed")

    if _is_left_out(facts, place):
        states.add("left_out")

    if "denied" in healths or entry.access == "denied":
        states.add("not_allowed")

    if not source.enabled or "offline" in healths or source.health == "unverified":
        states.add("cant_be_reached")
    elif dataset.health == "unverified":
        question = facts.questions.get(dataset.id)

        # Without a question nobody knows what is there. With one, only what was not found as it was.
        if question is None or (entry.id in question.lost and entry.id not in question.changed):
            states.add("cant_be_reached")
    elif dataset.health == "unknown":
        states.add("not_checked_yet")

    # Only a complete check sets this, so it stays true when the place goes away.
    if entry.presence == "missing":
        states.add("no_longer_in_folder")

    return states, question


def _is_left_out(facts: _Facts, place: _Place) -> bool:
    entry = place.entry

    if entry.access == "excluded" or entry.left_out_at or place.dataset.left_out_at:
        return True

    parts = entry.relative_path.split("/")

    return any(
        (entry.source_id, "/".join(parts[:length])) in facts.left_out_folders
        for length in range(1, len(parts))
    )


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

    return {"locked"} if read.state == "locked" else {"couldnt_be_read"}


def _change_of(facts: _Facts, entry: Entry) -> Change | None:
    if entry.id not in facts.replaced:
        return None

    if entry.content_id is None:
        # A file that is still growing has no bytes to look at yet.
        return None if entry.stability == "growing" else "not_looked_at"

    return "looked_at" if entry.id in facts.marks_left else None


def _copies_of(facts: _Facts, entry: Entry) -> tuple[SameFile, ...]:
    assert entry.content_id is not None
    found: list[_Place] = []

    for place in facts.others.get(entry.content_id, ()):
        states, _question = _place_states(facts, place)

        if place.entry.id != entry.id and not states & NO_DOWNLOAD:
            found.append(place)

    found.sort(key=lambda place: (place.entry.hidden_at is not None, place.entry.id))

    return tuple(
        SameFile(
            entry_id=place.entry.id,
            source_id=place.source.id,
            source_name=place.source.display_name,
            folder=place.entry.relative_path.rpartition("/")[0],
        )
        for place in found
    )


# ---------------------------------------------------------------- loading, in as few queries as possible


def _load_facts(db: Session, entry_ids: set[UUID]) -> _Facts:
    places = {place.entry.id: place for place in _load_places(db, Entry.id.in_(entry_ids))}
    entries = [place.entry for place in places.values()]
    content_ids = {entry.content_id for entry in entries if entry.content_id is not None}
    others: dict[UUID, list[_Place]] = defaultdict(list)

    if content_ids:
        same_bytes = _load_places(
            db,
            Entry.content_id.in_(content_ids),
            Entry.presence == "present",
            Entry.joined_into_id.is_(None),
            Entry.set_aside_at.is_(None),
        )

        for place in same_bytes:
            assert place.entry.content_id is not None
            others[place.entry.content_id].append(place)

    every_place = [*places.values(), *(place for found in others.values() for place in found)]
    waiting = {place.dataset.id for place in every_place if place.dataset.health == "unverified"}
    replaced = _load_replaced(db, entries)

    return _Facts(
        places=places,
        others=others,
        left_out_folders=_load_left_out_folders(db, {place.source.id for place in every_place}),
        questions={dataset_id: _load_question(db, dataset_id) for dataset_id in waiting},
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


def _load_left_out_folders(db: Session, source_ids: set[UUID]) -> set[tuple[UUID, str]]:
    rows = db.execute(
        select(Entry.source_id, Entry.relative_path).where(
            Entry.source_id.in_(source_ids), Entry.kind == "directory", Entry.left_out_at.is_not(None)
        )
    )

    return {(source_id, path) for source_id, path in rows}


def _load_question(db: Session, dataset_id: UUID) -> _Question | None:
    run = open_question(db, dataset_id)

    if run is None:
        return None

    changed = frozenset(UUID(entry_id) for entry_id in (run.detail or {}).get("changed", ()))

    return _Question(lost_entries(run), changed)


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

    answered = set(
        db.execute(
            select(VersionAnswer.entry_id, VersionAnswer.content_id).where(
                VersionAnswer.entry_id.in_(replaced)
            )
        ).tuples()
    )
    marks_left: set[UUID] = set()

    # Few files were ever replaced, so a look at each is cheap enough.
    for entry_id, content_ids in replaced.items():
        current = places[entry_id].entry.content_id

        if current is not None and any(
            (entry_id, content_id) not in answered and left_on(db, content_id, current)
            for content_id in content_ids
        ):
            marks_left.add(entry_id)

    return marks_left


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

    A place that is known to be away is not touched. Everything else is looked at on the real file,
    which never takes longer than `READ_CHECK_SECONDS`.
    """
    status = file_status(db, entry_id)
    entry = db.get_one(Entry, status.entry_id)

    if entry.kind != "file":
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

    reason = away[0] if away else None
    change = status.change

    for candidate_id in candidates:
        problem = _look_at(db, candidate_id)

        if problem is None:
            return replace(refusal, may_read=True, from_entry_id=candidate_id)

        # The first problem met is that of the file itself.
        if reason is None:
            reason = problem
            change = "not_looked_at" if problem == "file_changed" else change

    return replace(refusal, reason=reason, change=change)


def _look_at(db: Session, entry_id: UUID) -> FileStateName | None:
    """What keeps this one place from being read now, or None."""
    entry, source, dataset = db.execute(
        select(Entry, Source, Dataset)
        .join(Source, Source.id == Entry.source_id)
        .join(Dataset, Dataset.id == Entry.dataset_id)
        .where(Entry.id == entry_id)
    ).one()
    files = file_source(source)
    path = real_path(entry)
    year_folder = dataset.relative_path

    # Loaded here: the thread must not use the session.
    size_bytes, modified_at = entry.size_bytes, entry.modified_at

    def check() -> FileStateName | None:
        return _check_file(files, path, year_folder, size_bytes, modified_at)

    return _within_time_limit(source.root_path, check)


def _check_file(
    files: FileSource, path: str, year_folder: str, size_bytes: int | None, modified_at: datetime | None
) -> FileStateName | None:
    try:
        facts = files.stat(path)

        with files.open(path) as file:
            file.read(1)
    except FileSourceError as error:
        if error.code in ("denied", "unsafe"):
            return "not_allowed"

        # A mount that is gone leaves an empty folder, in which every file seems deleted.
        is_there = all(files.check(folder).state == "healthy" for folder in ("", year_folder))

        return "no_longer_in_folder" if error.code == "missing" and is_there else "cant_be_reached"

    if was_replaced(facts, size_bytes, modified_at):
        return "file_changed"

    return None


_waiting_slots = threading.BoundedSemaphore(MAX_WAITING_CHECKS)
# By source: a check that ran out of time and has not come back.
_hung_checks: dict[str, threading.Thread] = {}


def _within_time_limit(root_path: str, check: Callable[[], FileStateName | None]) -> FileStateName | None:
    """A call to a share that hangs can't be interrupted, so it runs in a thread that may be left behind."""
    hung = _hung_checks.get(root_path)

    # Asking a share that still hasn't answered would only leave one more thread behind.
    if hung is not None and hung.is_alive():
        return "cant_be_reached"

    if not _waiting_slots.acquire(blocking=False):
        return "cant_be_reached"

    answers: list[FileStateName | None] = []

    def run() -> None:
        try:
            answers.append(check())
        except Exception as error:
            # Only the kind: the message may hold a path of the NAS.
            logger.warning("A check whether a file can be read failed: %s", type(error).__name__)
        finally:
            _waiting_slots.release()

    thread = threading.Thread(target=run, name="read-check", daemon=True)
    thread.start()
    thread.join(READ_CHECK_SECONDS)

    if thread.is_alive():
        _hung_checks[root_path] = thread

        return "cant_be_reached"

    return answers[0] if answers else "cant_be_reached"
