"""The deciding half of a scan: which file is which, and whether the result can be believed.

Pure functions: they compare what the database knows with what was seen, and change nothing. The rules
protect owner edits, so every doubt ends in "change nothing and ask".

- A known file is **displaced** when its path is gone or now holds other bytes.
- An **arrival** is a path that holds bytes it did not hold before.
- One displaced file and one arrival with the same fingerprint are a **move**. More of either is not:
  then nobody can tell which file went where.
- When more than half of a dataset's files are displaced and not recognised as moved, the dataset gets
  a **question** for the owner, and nothing in it changes.
"""

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Literal
from uuid import UUID

from runback.sources.fingerprints import Fingerprint
from runback.sources.models import Entry
from runback.sources.observe import DatasetView, ObservedItem

QuestionReason = Literal["empty", "most_files_gone"]


@dataclass(frozen=True)
class Place:
    """A path in a dataset that was scanned."""

    dataset_id: UUID
    item: ObservedItem


@dataclass(frozen=True)
class Question:
    """Why nothing in a dataset was changed. The owner's answer covers exactly these entries."""

    reason: QuestionReason
    lost: frozenset[UUID]
    known_files: int


@dataclass(frozen=True)
class Move:
    entry: Entry
    # Where it is now: a path this scan found, or an entry that an earlier scan made for it.
    to: Place | Entry
    fingerprint: Fingerprint


@dataclass
class ScannedDataset:
    """A dataset that was listed completely, next to what was known about it."""

    id: UUID
    view: DatasetView
    known_files: list[Entry]
    known_directories: list[Entry]
    # Files that were never identified, because they were still growing or could not be read.
    unidentified_files: list[Entry]
    displaced: list[Entry] = field(default_factory=list)
    arrivals: list[ObservedItem] = field(default_factory=list)

    @property
    def lost_most_of_its_files(self) -> bool:
        return 2 * len(self.displaced) > len(self.known_files)


@dataclass
class Plan:
    moves: list[Move] = field(default_factory=list)
    questions: dict[UUID, Question] = field(default_factory=dict)


FingerprintOf = Callable[[Entry], Fingerprint | None]


def compare(
    dataset_id: UUID, view: DatasetView, present: Iterable[Entry], fingerprint_of: FingerprintOf
) -> ScannedDataset:
    known: dict[str, Entry] = {}
    known_directories: list[Entry] = []

    for entry in present:
        if entry.kind == "directory":
            known_directories.append(entry)
        else:
            known[entry.relative_path] = entry

    identified: list[Entry] = []
    unidentified: list[Entry] = []

    for entry in known.values():
        (unidentified if fingerprint_of(entry) is None else identified).append(entry)

    dataset = ScannedDataset(dataset_id, view, identified, known_directories, unidentified)

    for entry in identified:
        item = view.items.get(entry.relative_path)

        if (
            item is None
            or item.kind != "file"
            or (item.access == "ok" and item.fingerprint != fingerprint_of(entry))
        ):
            dataset.displaced.append(entry)

    for item in view.files:
        occupant = known.get(item.path)

        if item.fingerprint is not None and (
            occupant is None or fingerprint_of(occupant) != item.fingerprint
        ):
            dataset.arrivals.append(item)

    return dataset


def make_plan(
    datasets: list[ScannedDataset],
    *,
    holders: Mapping[Fingerprint, list[Entry]],
    fingerprint_of: FingerprintOf,
    is_verified: Callable[[Entry], bool],
    confirmed: Mapping[UUID, frozenset[UUID]],
) -> Plan:
    """`holders`: the present entries with a fingerprint, in every dataset. `is_verified`: the entry was
    seen in a complete scan of a healthy dataset. `confirmed`: the losses the owner agreed with.
    """
    questions: dict[UUID, Question] = {}

    # A dataset with a question gives and takes no files, which can raise the losses of another one.
    while True:
        usable = [dataset for dataset in datasets if dataset.id not in questions]
        moves = _find_moves(usable, holders, fingerprint_of, is_verified)
        new_questions = {
            dataset.id: question
            for dataset in usable
            if (question := _question(dataset, usable, moves, confirmed)) is not None
        }

        if not new_questions:
            return Plan(moves, questions)

        questions.update(new_questions)


def _find_moves(
    datasets: list[ScannedDataset],
    holders: Mapping[Fingerprint, list[Entry]],
    fingerprint_of: FingerprintOf,
    is_verified: Callable[[Entry], bool],
) -> list[Move]:
    displaced: dict[Fingerprint, list[Entry]] = defaultdict(list)
    arrivals: dict[Fingerprint, list[Place]] = defaultdict(list)
    displaced_ids: set[UUID] = set()
    scanned_ids = {dataset.id for dataset in datasets}

    for dataset in datasets:
        for entry in dataset.displaced:
            fingerprint = fingerprint_of(entry)
            assert fingerprint is not None
            displaced[fingerprint].append(entry)
            displaced_ids.add(entry.id)

        for item in dataset.arrivals:
            assert item.fingerprint is not None
            arrivals[item.fingerprint].append(Place(dataset.id, item))

    moves: list[Move] = []

    for fingerprint, entries in displaced.items():
        if len(entries) != 1:
            continue

        entry = entries[0]
        targets: list[Place | Entry] = list(arrivals[fingerprint])

        # The two folders were scanned at different times: the file already got an entry of its own
        # at its new path. It can only be a move when both were never seen side by side.
        targets.extend(
            holder
            for holder in holders.get(fingerprint, ())
            if holder.id not in displaced_ids
            and holder.first_seen_at > entry.last_seen_at
            and (holder.dataset_id in scanned_ids or is_verified(holder))
        )

        if len(targets) == 1 and _is_certain(entry, targets[0], fingerprint):
            moves.append(Move(entry, targets[0], fingerprint))

    return moves


def _is_certain(entry: Entry, target: Place | Entry, fingerprint: Fingerprint) -> bool:
    if fingerprint.kind == "full":
        return True

    # Samples alone are not proof. Within one scan the same time as well is; across scans the owner
    # decides, from a suggestion.
    return (
        isinstance(target, Place)
        and target.item.facts is not None
        and target.item.facts.modified_at == entry.modified_at
    )


def _question(
    dataset: ScannedDataset,
    usable: list[ScannedDataset],
    moves: list[Move],
    confirmed: Mapping[UUID, frozenset[UUID]],
) -> Question | None:
    by_id = {other.id: other for other in usable}
    moved: set[UUID] = set()

    for move in moves:
        target = by_id.get(move.to.dataset_id)

        # Two year folders that were mounted in each other's place look like many moves. A dataset
        # that lost most of its own files is therefore no proof that files moved into it.
        if target is None or target.id == dataset.id or not target.lost_most_of_its_files:
            moved.add(move.entry.id)

    lost = {entry.id for entry in dataset.displaced if entry.id not in moved}
    question: Question | None = None

    if 2 * len(lost) > len(dataset.known_files):
        question = Question("most_files_gone", frozenset(lost), len(dataset.known_files))
    elif dataset.view.is_empty and not dataset.known_files:
        others = [*dataset.known_directories, *dataset.unidentified_files]
        gone = {entry.id for entry in others if entry.relative_path not in dataset.view.items}

        if gone:
            question = Question("empty", frozenset(gone), 0)

    if question is None or question.lost <= confirmed.get(dataset.id, frozenset()):
        return None

    return question


@dataclass(frozen=True)
class PathChange:
    source_id: UUID
    old_path: str
    new_source_id: UUID
    new_path: str


FolderPlace = tuple[UUID, str]


def renamed_folders(
    gone: Iterable[Entry],
    changes: Iterable[PathChange],
    can_take: Callable[[Entry, FolderPlace], bool],
) -> dict[UUID, FolderPlace]:
    """Folders that kept their identity under another path, by entry id.

    A folder was renamed when it is gone and every file that moved out of it is now at the same place
    below one new folder. Without such a file, or with two answers, it is not recognised.
    """
    gone_folders = {(folder.source_id, folder.relative_path): folder for folder in gone}
    targets: dict[UUID, set[FolderPlace | None]] = defaultdict(set)

    for change in changes:
        parts = change.old_path.split("/")

        for length in range(1, len(parts)):
            folder = gone_folders.get((change.source_id, "/".join(parts[:length])))

            if folder is None:
                continue

            inside = "/" + "/".join(parts[length:])
            new_folder = change.new_path.removesuffix(inside)
            is_same_place = new_folder != change.new_path and new_folder != ""
            targets[folder.id].add((change.new_source_id, new_folder) if is_same_place else None)

    folders = {folder.id: folder for folder in gone_folders.values()}
    claims: dict[FolderPlace, list[UUID]] = defaultdict(list)

    for folder_id, places in targets.items():
        place = next(iter(places))

        if len(places) == 1 and place is not None and can_take(folders[folder_id], place):
            claims[place].append(folder_id)

    return {claimants[0]: place for place, claimants in claims.items() if len(claimants) == 1}
