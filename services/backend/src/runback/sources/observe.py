"""The reading half of a scan: what is in a dataset right now. Changes nothing, in the files or here.

Paths are kept as the database stores them (`core.paths.storable_path`), so both sides compare.
"""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal

from runback.core import clock
from runback.core.db import Json
from runback.core.paths import storable_path
from runback.sources.contracts import (
    DirectoryListing,
    FileErrorCode,
    FileFacts,
    FileSource,
    FileSourceError,
    ListingError,
    RootState,
)
from runback.sources.fingerprints import FileChangedWhileReading, Fingerprint, take_fingerprint
from runback.sources.models import Access, EntryKind

YEAR_FOLDER = re.compile(r"(19|20)[0-9]{2}")
# Enough to recognise a disk by; a folder with thousands of names needs no more.
TOP_LEVEL_NAMES_KEPT = 100

ViewState = Literal["complete", "incomplete", "offline", "denied"]

ACCESS_BY_ERROR: dict[FileErrorCode, Access] = {
    "denied": "denied",
    "unreadable": "unreadable",
    "unsafe": "excluded",
    "missing": "unreadable",
}


@dataclass(frozen=True)
class KnownFile:
    """What the last scan saved about a present file."""

    size_bytes: int | None
    modified_at: datetime | None
    device: int | None
    inode: int | None
    # None while the file is still being written, or when it could not be read.
    fingerprint: Fingerprint | None
    # Since when a growing file has had this size and time.
    unchanged_since: datetime | None


@dataclass
class ObservedItem:
    path: str
    # As the file system gave it: bytes that are not UTF-8 are surrogates.
    raw_path: str
    kind: EntryKind
    facts: FileFacts | None
    access: Access = "ok"
    # None for a directory, a file that is still being written and one that cannot be read.
    fingerprint: Fingerprint | None = None
    is_growing: bool = False

    @property
    def raw_name(self) -> str:
        return self.raw_path.rpartition("/")[2]


@dataclass(frozen=True)
class ScanProblem:
    path: str
    code: str
    detail: str


@dataclass
class DatasetView:
    """`complete`: every folder was listed, so a file that is not here is not in this dataset."""

    path: str
    state: ViewState = "complete"
    items: dict[str, ObservedItem] = field(default_factory=dict)
    # Links and special files: never followed or opened, and no reason to distrust the scan.
    skipped: list[str] = field(default_factory=list)
    problems: list[ScanProblem] = field(default_factory=list)
    # Paths that exist, or existed a moment ago, but could not be looked into. Whatever is known at or
    # below them was not seen, which says nothing about whether it is still there.
    unseen: set[str] = field(default_factory=set)
    identity: Json = field(default_factory=dict)
    # The top folder lists nothing at all, which is also how a lost mount looks.
    is_empty: bool = False
    # The top folder went away during the scan, so nothing that was seen can be trusted.
    was_lost: bool = False

    @property
    def files(self) -> list[ObservedItem]:
        return [item for item in self.items.values() if item.kind == "file"]

    def leave_unseen(self, path: str) -> None:
        self.unseen.add(path)
        self.state = "incomplete"

    def covers(self, path: str) -> bool:
        """Whether the absence of this path would mean something."""
        while path not in self.unseen:
            if path in (self.path, ""):
                return True

            path = path.rpartition("/")[0]

        return False


@dataclass(frozen=True)
class StabilityRule:
    stable_after: timedelta
    # The demo library is finished before the app starts, however new its files are.
    trust_new_files: bool = False

    def is_settled(self, facts: FileFacts, known: KnownFile | None) -> bool:
        now = clock.now()

        if self.trust_new_files:
            return True

        if facts.modified_at is not None and now - facts.modified_at >= self.stable_after:
            return True

        # A time in the future, or none at all: then only seeing the same file twice tells.
        return (
            known is not None
            and known.unchanged_since is not None
            and known.size_bytes == facts.size_bytes
            and known.modified_at == facts.modified_at
            and now - known.unchanged_since >= self.stable_after
        )


def is_year_folder(name: str) -> bool:
    return YEAR_FOLDER.fullmatch(name) is not None


def year_folders(listing: DirectoryListing) -> list[str]:
    """Each is a dataset of its own: on a NAS it is usually a separate mount that can fail alone."""
    names = {entry.name for entry in listing.entries if entry.facts.kind == "directory"}
    # A year that is there but refuses to be looked at is still a year.
    names |= {
        error.relative_path.rpartition("/")[2]
        for error in listing.errors
        if error.kind == "directory" and error.code != "missing"
    }

    return sorted(name for name in names if is_year_folder(name))


def observe_dataset(
    files: FileSource,
    dataset_path: str,
    *,
    known: Mapping[str, KnownFile],
    other_datasets: frozenset[str],
    stability: StabilityRule,
    keep_going: Callable[[int], None],
    remembered: Callable[[str, FileFacts], Fingerprint | None],
    remember: Callable[[str, FileFacts, Fingerprint], None],
) -> DatasetView:
    """Lists the dataset, then reads the files that are new or look different.

    `keep_going` gets the number of files so far and raises when the job has to stop. `remembered` and
    `remember` keep fingerprints over a restart, so an interrupted first scan does not start again.
    """
    view = DatasetView(dataset_path)
    status = files.check(dataset_path)

    if status.state in ("offline", "denied"):
        view.state = "offline" if status.state == "offline" else "denied"
        view.problems.append(_root_problem(dataset_path, status.state))
        return view

    view.is_empty = status.evidence.get("is_empty") is True
    _list_everything(files, view, other_datasets, keep_going)

    for index, item in enumerate(view.files):
        keep_going(index)

        if item.facts is not None:
            _identify(files, view, item, known.get(item.path), stability, remembered, remember)

    _check_still_there(files, view, status.evidence)
    view.identity = _identity(view, status.evidence)

    return view


def _list_everything(
    files: FileSource,
    view: DatasetView,
    other_datasets: frozenset[str],
    keep_going: Callable[[int], None],
) -> None:
    try:
        root_facts: FileFacts | None = files.stat(view.path)
    except FileSourceError as error:
        root_facts = None
        _add_problem(view, view.path, error.code)
        view.leave_unseen(storable_path(view.path)[0])

    root = ObservedItem(storable_path(view.path)[0], view.path, "directory", root_facts)
    view.items[root.path] = root
    pending = [root]
    file_count = 0

    while pending:
        folder = pending.pop()
        keep_going(file_count)
        listing = files.list_directory(folder.raw_path)

        if not listing.complete:
            view.leave_unseen(folder.path)

        for problem in listing.errors:
            if problem.relative_path == folder.raw_path:
                _add_problem(view, problem.relative_path, problem.code)
                folder.access = ACCESS_BY_ERROR[problem.code]
            elif problem.relative_path not in other_datasets:
                _add_unreadable_child(view, problem)

        for entry in listing.entries:
            if entry.relative_path in other_datasets:
                continue

            path = storable_path(entry.relative_path)[0]

            if entry.facts.kind == "directory":
                item = ObservedItem(path, entry.relative_path, "directory", entry.facts)
                pending.append(item)
            elif entry.facts.kind == "file":
                item = ObservedItem(path, entry.relative_path, "file", entry.facts)
                file_count += 1
            else:
                view.skipped.append(path)
                continue

            view.items[path] = item


def _add_unreadable_child(view: DatasetView, problem: ListingError) -> None:
    path = storable_path(problem.relative_path)[0]

    if problem.kind == "link":
        view.skipped.append(path)
        return

    _add_problem(view, problem.relative_path, problem.code)

    if problem.code == "missing" or problem.kind not in ("file", "directory"):
        # Gone between listing and looking, or nobody can say what it is. It may be a folder with files
        # in it, so what is known at this path stays as it is until a later scan can tell.
        view.leave_unseen(path)
        return

    if problem.kind == "directory":
        view.leave_unseen(path)

    access = ACCESS_BY_ERROR[problem.code]
    view.items[path] = ObservedItem(path, problem.relative_path, problem.kind, None, access)


def _identify(
    files: FileSource,
    view: DatasetView,
    item: ObservedItem,
    known: KnownFile | None,
    stability: StabilityRule,
    remembered: Callable[[str, FileFacts], Fingerprint | None],
    remember: Callable[[str, FileFacts, Fingerprint], None],
) -> None:
    """Sets the fingerprint, reading the file only when its facts differ from the last scan."""
    facts = item.facts
    assert facts is not None

    if known is not None and known.fingerprint is not None and _looks_untouched(facts, known):
        item.fingerprint = known.fingerprint
        return

    settled = stability.is_settled(facts, known)
    # Same size, other time: the bytes tell at once whether anything changed, also in a fresh file.
    may_be_touched_only = (
        known is not None
        and known.fingerprint is not None
        and known.fingerprint.size_bytes == facts.size_bytes
    )

    if not settled and not may_be_touched_only:
        item.is_growing = True
        return

    fingerprint = remembered(item.path, facts)

    if fingerprint is None:
        try:
            fingerprint = take_fingerprint(files, item.raw_path, facts.size_bytes)
            facts_afterwards = files.stat(item.raw_path)
        except FileChangedWhileReading:
            item.is_growing = True
            return
        except FileSourceError as error:
            _add_problem(view, item.raw_path, error.code)

            if error.code == "missing":
                view.leave_unseen(item.path)

            item.access = ACCESS_BY_ERROR[error.code]
            return

        if (facts_afterwards.size_bytes, facts_afterwards.modified_at) != (
            facts.size_bytes,
            facts.modified_at,
        ):
            item.is_growing = True
            return

        remember(item.path, facts, fingerprint)

    if not settled and known is not None and fingerprint != known.fingerprint:
        # Other bytes in a file that was written to a moment ago: there may be more to come.
        item.is_growing = True
        return

    item.fingerprint = fingerprint


def _looks_untouched(facts: FileFacts, known: KnownFile) -> bool:
    if facts.size_bytes != known.size_bytes or facts.modified_at != known.modified_at:
        return False

    # Another file with the same size and time, such as one that was renamed over this one. File
    # numbers mean nothing after a remount, so they only count on the same device.
    return facts.device != known.device or facts.inode == known.inode


def _check_still_there(files: FileSource, view: DatasetView, evidence_before: Json) -> None:
    """A share that disappears during a scan may answer with errors, or with an empty folder."""
    status = files.check(view.path)
    is_same_folder = all(status.evidence.get(name) == evidence_before[name] for name in ("device", "inode"))

    if status.state in ("offline", "denied") or not is_same_folder:
        view.state = "incomplete"
        view.was_lost = True
        view.problems.append(_root_problem(view.path, "offline" if status.state != "denied" else "denied"))
    elif status.evidence.get("is_empty") != evidence_before.get("is_empty"):
        view.state = "incomplete"
        view.was_lost = True


def _identity(view: DatasetView, evidence: Json) -> Json:
    depth = 0 if view.path == "" else view.path.count("/") + 1
    top_level = sorted(
        path.rpartition("/")[2] for path in view.items if path != view.path and path.count("/") == depth
    )

    return {
        "device": evidence.get("device"),
        "inode": evidence.get("inode"),
        "is_mount": evidence.get("is_mount"),
        "top_level": top_level[:TOP_LEVEL_NAMES_KEPT],
    }


PROBLEM_DETAILS: dict[FileErrorCode, str] = {
    "missing": "It disappeared while Runback was looking.",
    "denied": "Runback has no permission to read this.",
    "unreadable": "The storage reported an error while reading this.",
    "unsafe": "This leads outside the folder, so Runback does not open it.",
}


def _add_problem(view: DatasetView, raw_path: str, code: FileErrorCode) -> None:
    view.problems.append(ScanProblem(storable_path(raw_path)[0], code, PROBLEM_DETAILS[code]))


def _root_problem(path: str, state: RootState) -> ScanProblem:
    if state == "denied":
        return ScanProblem(path, "denied", "Runback has no permission to open this folder.")

    return ScanProblem(path, "offline", "This folder cannot be reached.")
