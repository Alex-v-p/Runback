"""The writing half of a scan: brings the entries in line with what was seen, in one transaction.

`planning` decides which files moved and which datasets need the owner's answer. This module applies
that plan in two steps, because files can swap paths: everything that leaves a path is taken off it
first, then everything is put where it is now.
"""

from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from itertools import batched
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from runback.sources import owner_data
from runback.sources.entries import (
    Location,
    assign_content,
    fingerprint_of_content,
    forget_content,
    held_content,
    link_parents,
    mark_missing,
    mark_present,
    observed_facts,
    set_if_changed,
)
from runback.sources.fingerprints import Fingerprint
from runback.sources.models import Content, Dataset, Entry, Source
from runback.sources.observe import DatasetView, ObservedItem
from runback.sources.planning import (
    FolderPlace,
    Move,
    PathChange,
    Place,
    Plan,
    Question,
    ScannedDataset,
    compare,
    make_plan,
    renamed_folders,
)

IDS_PER_QUERY = 5000

PathKey = tuple[UUID, str]


@dataclass(frozen=True)
class FileChange:
    """One file whose history should mention this scan."""

    kind: str
    entry_id: UUID
    dataset_id: UUID
    label: str
    summary: str
    details: dict[str, object]


@dataclass
class DatasetResult:
    added: int = 0
    changed: int = 0
    missing: int = 0
    moved: int = 0
    growing: int = 0


@dataclass
class Reconciled:
    questions: dict[UUID, Question]
    results: dict[UUID, DatasetResult]
    changes: list[FileChange] = field(default_factory=list)
    # Files whose bytes or place are new to the other features.
    ready: list[tuple[Content, Entry]] = field(default_factory=list)


def reconcile(
    db: Session,
    *,
    sources: Mapping[UUID, Source],
    datasets: Mapping[UUID, Dataset],
    views: Mapping[UUID, DatasetView],
    confirmed: Mapping[UUID, frozenset[UUID]],
    now: datetime,
) -> Reconciled:
    """`views` holds the datasets that could be listed, completely or not."""
    return _Reconciliation(db, sources, datasets, views, confirmed, now).run()


class _Reconciliation:
    def __init__(
        self,
        db: Session,
        sources: Mapping[UUID, Source],
        datasets: Mapping[UUID, Dataset],
        views: Mapping[UUID, DatasetView],
        confirmed: Mapping[UUID, frozenset[UUID]],
        now: datetime,
    ) -> None:
        self._db = db
        self._sources = sources
        self._datasets = datasets
        self._views = views
        self._confirmed = confirmed
        self._now = now

        self._fingerprints: dict[UUID, Fingerprint] = {}
        # The entries that hold a path right now, and those that held it last.
        self._present: dict[PathKey, Entry] = {}
        self._missing: dict[PathKey, list[Entry]] = defaultdict(list)
        self._present_by_dataset: dict[UUID, list[Entry]] = defaultdict(list)
        self._holders: dict[Fingerprint, list[Entry]] = defaultdict(list)
        self._missing_holders: dict[Fingerprint, list[Entry]] = defaultdict(list)

        self._results: dict[UUID, DatasetResult] = defaultdict(DatasetResult)
        self._changes: list[FileChange] = []
        self._ready: dict[UUID, tuple[Content, Entry]] = {}
        # Entries that were given a place or revived in this scan.
        self._placed: set[UUID] = set()

    def run(self) -> Reconciled:
        self._load()

        complete = [
            compare(dataset_id, view, self._present_by_dataset[dataset_id], self._fingerprint_of)
            for dataset_id, view in self._views.items()
            if view.state == "complete"
        ]
        plan = make_plan(
            complete,
            holders=self._holders,
            fingerprint_of=self._fingerprint_of,
            is_verified=self._is_verified,
            confirmed=self._confirmed,
        )
        partial = [
            (dataset_id, view) for dataset_id, view in self._views.items() if view.state == "incomplete"
        ]

        for dataset_id, view in partial:
            question = self._question_about_partial(dataset_id, view)

            if question is not None:
                plan.questions[dataset_id] = question

        usable = [dataset for dataset in complete if dataset.id not in plan.questions]
        self._apply(plan, usable)

        for dataset_id, view in partial:
            if dataset_id not in plan.questions:
                self._add_without_concluding(dataset_id, view)

        self._db.flush()

        if self._placed:
            link_parents(self._db)

        self._stamp_seen(usable, [item for item in partial if item[0] not in plan.questions])

        return Reconciled(plan.questions, self._results, self._changes, list(self._ready.values()))

    # ---------------------------------------------------------------- what is known

    def _load(self) -> None:
        source_ids = {self._datasets[dataset_id].source_id for dataset_id in self._views}
        fingerprints = {
            item.fingerprint.value
            for view in self._views.values()
            for item in view.files
            if item.fingerprint is not None
        }

        rows = self._db.execute(
            select(Entry, Content)
            .outerjoin(Content, Content.id == Entry.content_id)
            .where(Entry.source_id.in_(source_ids), Entry.joined_into_id.is_(None))
            .order_by(Entry.missing_since, Entry.id)
            .with_for_update(of=Entry, key_share=True)
        ).all()

        for entry, content in rows:
            self._remember(entry, content)

            if entry.presence == "present":
                self._present[entry.source_id, entry.relative_path] = entry
                self._present_by_dataset[entry.dataset_id].append(entry)
            else:
                self._missing[entry.source_id, entry.relative_path].append(entry)

        # The same bytes in the sources that this scan does not cover.
        for values in batched(sorted(fingerprints), IDS_PER_QUERY, strict=False):
            elsewhere = self._db.execute(
                select(Entry, Content)
                .join(Content, Content.id == Entry.content_id)
                .join(Source, Source.id == Entry.source_id)
                .where(
                    Content.fingerprint.in_(values),
                    Entry.source_id.not_in(source_ids),
                    Entry.joined_into_id.is_(None),
                    Source.removed_at.is_(None),
                )
                .order_by(Entry.missing_since, Entry.id)
                .with_for_update(of=Entry, key_share=True)
            ).all()

            for entry, content in elsewhere:
                self._remember(entry, content)

        lost = {
            fingerprint.value
            for dataset_id in self._views
            for entry in self._present_by_dataset[dataset_id]
            if (fingerprint := self._fingerprint_of(entry)) is not None
        } - fingerprints

        # Files that are gone here and that an earlier scan found in another source.
        for values in batched(sorted(lost), IDS_PER_QUERY, strict=False):
            for entry, content in self._db.execute(
                select(Entry, Content)
                .join(Content, Content.id == Entry.content_id)
                .join(Source, Source.id == Entry.source_id)
                .where(
                    Content.fingerprint.in_(values),
                    Entry.source_id.not_in(source_ids),
                    Entry.joined_into_id.is_(None),
                    Source.removed_at.is_(None),
                )
                .with_for_update(of=Entry, key_share=True)
            ).all():
                self._remember(entry, content)

    def _remember(self, entry: Entry, content: Content | None) -> None:
        if content is None or entry.kind != "file":
            return

        fingerprint = fingerprint_of_content(content)
        self._fingerprints[entry.id] = fingerprint
        holders = self._holders if entry.presence == "present" else self._missing_holders
        holders[fingerprint].append(entry)

    def _fingerprint_of(self, entry: Entry) -> Fingerprint | None:
        return self._fingerprints.get(entry.id)

    def _is_verified(self, entry: Entry) -> bool:
        """Whether an entry outside the complete part of this scan is certainly where it says."""
        if entry.dataset_id in self._views:
            return False

        dataset = self._db.get_one(Dataset, entry.dataset_id)

        return (
            dataset.health == "healthy"
            and dataset.last_complete_scan_at is not None
            and dataset.last_complete_scan_at >= entry.first_seen_at
        )

    def _question_about_partial(self, dataset_id: UUID, view: DatasetView) -> Question | None:
        """An incomplete scan only adds files. Not even that when it looks like another disk."""
        if view.was_lost:
            return None

        known = [
            entry
            for entry in self._present_by_dataset[dataset_id]
            if self._fingerprint_of(entry) is not None and view.covers(entry.relative_path)
        ]
        lost = [
            entry
            for entry in known
            if (item := view.items.get(entry.relative_path)) is None
            or (item.access == "ok" and item.fingerprint != self._fingerprint_of(entry))
        ]

        if 2 * len(lost) <= len(known):
            return None

        return Question("most_files_gone", frozenset(entry.id for entry in lost), len(known))

    # ---------------------------------------------------------------- a complete scan

    def _apply(self, plan: Plan, datasets: list[ScannedDataset]) -> None:
        moves = {move.entry.id: move for move in plan.moves}
        folder_places = self._renamed_folders(plan.moves, datasets)
        origins = {move.entry.id: Location.of(move.entry) for move in plan.moves}

        self._empty_paths(datasets, moves, folder_places)

        for dataset in datasets:
            self._place_folders(dataset.id, dataset.view, folder_places)

        for move in plan.moves:
            self._place_moved_file(move, origins[move.entry.id])

        for dataset in datasets:
            for item in dataset.view.files:
                self._place_file(dataset.id, item)

    def _renamed_folders(
        self, moves: Iterable[Move], datasets: list[ScannedDataset]
    ) -> dict[FolderPlace, Entry]:
        gone = {
            folder.id: folder
            for dataset in datasets
            for folder in dataset.known_directories
            if self._is_gone(folder, dataset.view)
        }
        seen = {
            (self._source_id(dataset.id), item.path)
            for dataset in datasets
            for item in dataset.view.items.values()
            if item.kind == "directory"
        }

        def can_take(folder: Entry, place: FolderPlace) -> bool:
            occupant = self._present.get(place)

            # An occupant was found by an earlier scan of only that side. It can only be the same folder
            # when both were never seen side by side.
            return place in seen and (
                occupant is None
                or (occupant.kind == "directory" and occupant.first_seen_at > folder.last_seen_at)
            )

        changes = [
            PathChange(
                move.entry.source_id,
                move.entry.relative_path,
                self._source_id(move.to.dataset_id),
                move.to.item.path if isinstance(move.to, Place) else move.to.relative_path,
            )
            for move in moves
        ]
        places = renamed_folders(gone.values(), changes, can_take)

        return {place: gone[folder_id] for folder_id, place in places.items()}

    def _empty_paths(
        self,
        datasets: list[ScannedDataset],
        moves: Mapping[UUID, Move],
        folder_places: Mapping[FolderPlace, Entry],
    ) -> None:
        """Step one: everything that is not where it was gives up its path."""
        renamed_ids = {folder.id for folder in folder_places.values()}
        taken_paths = {
            (self._source_id(move.to.dataset_id), move.to.item.path)
            for move in moves.values()
            if isinstance(move.to, Place)
        }

        for dataset in datasets:
            for entry in list(self._present_by_dataset[dataset.id]):
                key = (entry.source_id, entry.relative_path)

                if entry.id in moves or entry.id in renamed_ids:
                    self._take_off(entry)
                elif self._is_gone(entry, dataset.view):
                    self._take_off(entry)
                    self._report_missing(entry)
                elif entry.kind == "file" and key in taken_paths:
                    self._take_off(entry)

                    # A file that was still being written and turns out to be a known one is not a
                    # loss: `_place_moved_file` joins the two.
                    if self._fingerprint_of(entry) is not None:
                        self._report_missing(entry)

        for move in moves.values():
            if isinstance(move.to, Entry):
                self._take_off(move.to)

        for place in folder_places:
            occupant = self._present.get(place)

            if occupant is not None:
                self._take_off(occupant)

        self._db.flush()

    def _take_off(self, entry: Entry) -> None:
        key = (entry.source_id, entry.relative_path)

        if self._present.get(key) is entry:
            del self._present[key]
            self._missing[key].append(entry)

        mark_missing(entry, self._now)

    def _report_missing(self, entry: Entry) -> None:
        if entry.kind != "file":
            return

        self._results[entry.dataset_id].missing += 1
        self._changes.append(
            FileChange(
                "file.missing",
                entry.id,
                entry.dataset_id,
                entry.name,
                f"{entry.name} is no longer in its folder",
                {"path": entry.relative_path},
            )
        )

    @staticmethod
    def _is_gone(entry: Entry, view: DatasetView) -> bool:
        item = view.items.get(entry.relative_path)

        return item is None or item.kind != entry.kind

    # ---------------------------------------------------------------- putting things in place

    def _place_folders(
        self, dataset_id: UUID, view: DatasetView, renamed: Mapping[FolderPlace, Entry]
    ) -> None:
        source_id = self._source_id(dataset_id)

        for item in view.items.values():
            if item.kind != "directory":
                continue

            key = (source_id, item.path)
            folder = self._present.get(key)

            if folder is not None and folder.kind != "directory":
                # Only in an incomplete scan: otherwise the file has given up its path.
                continue

            if folder is None:
                folder = renamed.get(key)
                joined = self._entry_first_seen_here(key, "directory") if folder is not None else None

                if folder is None:
                    folder = self._entry_last_here(key, "directory")

                folder = self._settle(folder, dataset_id, item)

                if joined is not None:
                    joined.joined_into_id = folder.id

            set_if_changed(folder, "access", item.access)

            if item.facts is not None:
                self._update_facts(folder, item)

    def _place_moved_file(self, move: Move, origin: Location) -> None:
        entry = move.entry

        if isinstance(move.to, Entry):
            found = move.to
            location = Location.of(found)
            self._claim(entry, location)
            self._join(found, entry)
        else:
            dataset_id, item = move.to.dataset_id, move.to.item
            key = (self._source_id(dataset_id), item.path)
            self._claim(entry, self._location(dataset_id, item))
            unfinished = self._never_identified(key)

            if unfinished is not None:
                self._join(unfinished, entry)

        entry.access = "ok"
        entry.stability = "stable"

        if entry.content_id is None:
            assign_content(self._db, entry, move.fingerprint, self._now)

        self._results[entry.dataset_id].moved += 1
        self._changes.append(
            FileChange(
                "file.moved",
                entry.id,
                entry.dataset_id,
                entry.name,
                f"{origin.name} was moved or renamed",
                {
                    "path": {"before": origin.relative_path, "after": entry.relative_path},
                    "source_id": {"before": origin.source_id, "after": entry.source_id},
                    # Of a large file only samples were compared, together with its size and time.
                    "recognised_by": "all bytes" if move.fingerprint.kind == "full" else "samples",
                },
            )
        )
        self._announce(entry)

    def _place_file(self, dataset_id: UUID, item: ObservedItem, *, may_replace: bool = True) -> None:
        """The file at a path that no move claimed."""
        key = (self._source_id(dataset_id), item.path)
        entry = self._present.get(key)

        if entry is not None and entry.kind != item.kind:
            # Only in an incomplete scan: otherwise the old entry has given up its path.
            return

        if entry is not None and entry.id in self._placed:
            return

        if entry is not None and (returned := self._known_as_missing(entry, item)) is not None:
            self._take_off(entry)
            self._db.flush()
            unfinished = entry
            entry = self._settle(returned, dataset_id, item)
            self._join(unfinished, entry)

        if entry is None:
            entry = self._entry_to_revive(key, item, is_complete=may_replace)
            is_new = entry is None
            entry = self._settle(entry, dataset_id, item)
            # A complete scan showed that the earlier file is gone. Its entry has the size and time of
            # this one now, so it must not keep the earlier bytes: the next scan would believe them.
            may_replace = True

            if is_new:
                self._results[dataset_id].added += 1
            elif item.access != "ok":
                self._forget_bytes(entry)

        known = self._fingerprint_of(entry)

        if known is not None and item.fingerprint != known and item.access == "ok" and not may_replace:
            return

        if item.access != "ok":
            set_if_changed(entry, "access", item.access)
            return

        set_if_changed(entry, "access", "ok")

        if item.is_growing:
            self._mark_growing(entry, item)
            return

        assert item.fingerprint is not None
        self._update_facts(entry, item)
        set_if_changed(entry, "stability", "stable")

        if entry.content_id is None or known != item.fingerprint:
            self._identify(entry, item.fingerprint)
        elif entry.id in self._placed:
            self._announce(entry)

    def _identify(self, entry: Entry, fingerprint: Fingerprint) -> None:
        content, was_replaced = assign_content(self._db, entry, fingerprint, self._now)
        self._fingerprints[entry.id] = fingerprint

        if was_replaced:
            self._results[entry.dataset_id].changed += 1
            was_hidden = entry.hidden_at is not None
            # The owner hid the earlier recording. A new one must never arrive unseen.
            entry.hidden_at = None
            self._changes.append(
                FileChange(
                    "file.replaced",
                    entry.id,
                    entry.dataset_id,
                    entry.name,
                    f"{entry.name} holds another file now"
                    + (", so it is no longer hidden" if was_hidden else ""),
                    {"path": entry.relative_path, "content_id": content.id, "was_hidden": was_hidden},
                )
            )

        self._announce(entry)

    def _mark_growing(self, entry: Entry, item: ObservedItem) -> None:
        assert item.facts is not None
        self._results[entry.dataset_id].growing += 1

        self._forget_bytes(entry)

        is_unchanged = (
            entry.size_bytes == item.facts.size_bytes
            and entry.modified_at == item.facts.modified_at
            and entry.stability == "growing"
        )
        since = (entry.file_identity or {}).get("since") if is_unchanged else None

        self._update_facts(entry, item)
        entry.stability = "growing"
        entry.file_identity = {**(entry.file_identity or {}), "since": since or self._now.isoformat()}

    def _forget_bytes(self, entry: Entry) -> None:
        if entry.content_id is not None:
            forget_content(self._db, entry, self._now)
            self._fingerprints.pop(entry.id, None)

    def _entry_to_revive(self, key: PathKey, item: ObservedItem, *, is_complete: bool) -> Entry | None:
        """The missing entry that this file brings back, if there is one."""
        here = [entry for entry in self._missing[key] if self._can_revive(entry, "file")]
        fingerprint = item.fingerprint

        if fingerprint is None:
            # Still growing or unreadable: it stands for the last file here until its bytes are known.
            return here[-1] if here else None

        same_bytes = [entry for entry in here if self._fingerprint_of(entry) == fingerprint]

        if same_bytes:
            return same_bytes[-1]

        if (elsewhere := self._missing_elsewhere(fingerprint)) is not None:
            return elsewhere

        if not is_complete and self._holders.get(fingerprint):
            # Perhaps a known file that moved here. Only a complete scan can tell, and it can still join
            # the two when this file has an entry of its own.
            return None

        return here[-1] if here else None

    def _missing_elsewhere(self, fingerprint: Fingerprint) -> Entry | None:
        """The only file with these bytes, when it was gone and now turns up in another place."""
        candidates = [
            entry
            for entry in self._missing_holders.get(fingerprint, ())
            if self._can_revive(entry, "file") and entry.missing_since != self._now
        ]
        is_only_one = (
            fingerprint.kind == "full"
            and len(candidates) == 1
            and not self._holders.get(fingerprint)
            and self._arrivals_of(fingerprint) == 1
        )

        return candidates[0] if is_only_one else None

    def _known_as_missing(self, entry: Entry, item: ObservedItem) -> Entry | None:
        """A file that was copied slowly gets an entry before its bytes are known. When they are, it may
        turn out to be a file that disappeared from its old path meanwhile.
        """
        if item.fingerprint is None or self._fingerprint_of(entry) is not None:
            return None

        missing = self._missing_elsewhere(item.fingerprint)

        return None if missing is None or held_content(self._db, entry.id) else missing

    def _arrivals_of(self, fingerprint: Fingerprint) -> int:
        return sum(item.fingerprint == fingerprint for view in self._views.values() for item in view.files)

    def _can_revive(self, entry: Entry, kind: str) -> bool:
        return entry.presence == "missing" and entry.kind == kind and entry.joined_into_id is None

    def _entry_last_here(self, key: PathKey, kind: str) -> Entry | None:
        candidates = [entry for entry in self._missing[key] if self._can_revive(entry, kind)]

        return candidates[-1] if candidates else None

    def _entry_first_seen_here(self, key: PathKey, kind: str) -> Entry | None:
        """The entry that just gave up this path to one that was known earlier."""
        candidate = self._entry_last_here(key, kind)

        return candidate if candidate is not None and candidate.missing_since == self._now else None

    def _never_identified(self, key: PathKey) -> Entry | None:
        candidate = self._entry_first_seen_here(key, "file")

        if candidate is None or self._fingerprint_of(candidate) is not None:
            return None

        return None if held_content(self._db, candidate.id) else candidate

    def _settle(self, entry: Entry | None, dataset_id: UUID, item: ObservedItem) -> Entry:
        """Gives the path to the entry, or to a new one."""
        location = self._location(dataset_id, item)

        if entry is not None:
            before = entry.relative_path, entry.source_id
            self._claim(entry, location)

            if entry.kind == "file" and before != (entry.relative_path, entry.source_id):
                self._results[dataset_id].moved += 1
                self._changes.append(
                    FileChange(
                        "file.moved",
                        entry.id,
                        dataset_id,
                        entry.name,
                        f"{entry.name} was missing and is back in another folder",
                        {"path": {"before": before[0], "after": entry.relative_path}},
                    )
                )
            elif entry.kind == "file" and item.fingerprint in (None, self._fingerprint_of(entry)):
                # Other bytes are reported as a replaced file.
                is_same_file = item.fingerprint is not None
                self._changes.append(
                    FileChange(
                        "file.returned",
                        entry.id,
                        dataset_id,
                        entry.name,
                        f"{entry.name} is back"
                        if is_same_file
                        else f"There is a file at the place of {entry.name} again, not read yet",
                        {"path": entry.relative_path, "is_same_file": is_same_file},
                    )
                )

            return entry

        entry = Entry(
            kind=item.kind,
            first_seen_at=self._now,
            last_seen_at=self._now,
            last_seen_generation=self._datasets[dataset_id].generation,
            presence="present",
            access="ok",
            stability="stable",
        )
        location.apply_to(entry)
        self._db.add(entry)
        self._db.flush()
        self._present[entry.source_id, entry.relative_path] = entry
        self._placed.add(entry.id)

        return entry

    def _claim(self, entry: Entry, location: Location) -> None:
        location.apply_to(entry)
        mark_present(entry)
        self._db.flush()
        self._present[entry.source_id, entry.relative_path] = entry
        self._placed.add(entry.id)

    def _join(self, found: Entry, entry: Entry) -> None:
        """`found` was made for a file that turned out to be `entry`."""
        found.joined_into_id = entry.id
        entry.hidden_at = entry.hidden_at or found.hidden_at
        owner_data.move_between_entries(self._db, found.id, entry.id)

    def _update_facts(self, entry: Entry, item: ObservedItem) -> None:
        for name, value in observed_facts(item).items():
            set_if_changed(entry, name, value)

    def _announce(self, entry: Entry) -> None:
        if entry.content_id is not None:
            self._ready[entry.id] = (self._db.get_one(Content, entry.content_id), entry)

    # ---------------------------------------------------------------- an incomplete scan

    def _add_without_concluding(self, dataset_id: UUID, view: DatasetView) -> None:
        """New files are safe to add. Everything else waits until the whole dataset can be listed."""
        if view.was_lost:
            return

        self._place_folders(dataset_id, view, {})

        for item in view.files:
            self._place_file(dataset_id, item, may_replace=False)

    # ---------------------------------------------------------------- helpers

    def _stamp_seen(
        self, complete: list[ScannedDataset], partial: Iterable[tuple[UUID, DatasetView]]
    ) -> None:
        for dataset in complete:
            self._stamp(dataset.id, None)

        for dataset_id, view in partial:
            if not view.was_lost:
                self._stamp(dataset_id, list(view.items))

        # Written past the loaded objects, for speed.
        for loaded in self._db.identity_map.values():
            if isinstance(loaded, Entry):
                self._db.expire(loaded, ["last_seen_at", "last_seen_generation"])

    def _stamp(self, dataset_id: UUID, paths: list[str] | None) -> None:
        statement = (
            update(Entry)
            .where(Entry.dataset_id == dataset_id, Entry.presence == "present")
            .values(last_seen_at=self._now, last_seen_generation=self._datasets[dataset_id].generation)
            .execution_options(synchronize_session=False)
        )

        for part in _parts(paths):
            self._db.execute(statement if part is None else statement.where(Entry.relative_path.in_(part)))

    def _source_id(self, dataset_id: UUID) -> UUID:
        dataset = self._datasets.get(dataset_id) or self._db.get_one(Dataset, dataset_id)

        return dataset.source_id

    def _location(self, dataset_id: UUID, item: ObservedItem) -> Location:
        source_id = self._source_id(dataset_id)

        return Location.observed(source_id, dataset_id, item, self._sources[source_id].display_name)


def _parts(paths: list[str] | None) -> Iterator[tuple[str, ...] | None]:
    if paths is None:
        yield None
        return

    yield from batched(paths, IDS_PER_QUERY, strict=False)
