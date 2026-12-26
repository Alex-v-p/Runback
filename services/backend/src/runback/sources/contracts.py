"""The only way to touch recordings. There is no method that writes, renames or deletes."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import BinaryIO, Literal, Protocol

from sqlalchemy.orm import Session

from runback.core.db import Json
from runback.sources.models import Content, Entry

RootState = Literal["healthy", "offline", "denied", "unverified"]
FileKind = Literal["directory", "file", "link", "special"]
FileErrorCode = Literal["missing", "denied", "unreadable", "unsafe"]


class FileSourceError(Exception):
    """One path could not be used. Says nothing about whether the file was deleted."""

    def __init__(self, code: FileErrorCode, relative_path: str) -> None:
        super().__init__(f"{code}: {relative_path!r}")

        self.code = code
        self.relative_path = relative_path


@dataclass(frozen=True)
class RootStatus:
    """`unverified`: reachable but empty, which is also how a folder looks when its mount is gone."""

    state: RootState
    # Facts to compare with the identity saved earlier, such as device and inode.
    evidence: Json = field(default_factory=dict)


@dataclass(frozen=True)
class FileFacts:
    kind: FileKind
    size_bytes: int
    # None when the file system reports a time that no calendar holds.
    modified_at: datetime | None
    device: int
    inode: int


@dataclass(frozen=True)
class ListedEntry:
    """`name` keeps bytes that are not UTF-8 as surrogates (`os.fsencode` gives them back)."""

    name: str
    relative_path: str
    facts: FileFacts


@dataclass(frozen=True)
class ListingError:
    relative_path: str
    code: FileErrorCode
    # What the folder says about a child whose own facts cannot be read. None: it does not say.
    kind: FileKind | None = None


@dataclass(frozen=True)
class DirectoryListing:
    """Without `complete`, an absent name proves nothing. Entries with an error of their own do exist."""

    entries: tuple[ListedEntry, ...]
    complete: bool
    errors: tuple[ListingError, ...] = ()


class FileSource(Protocol):
    """A read-only root. Paths are relative to it, with '' for the root itself."""

    def check(self, dataset_path: str) -> RootStatus: ...

    def list_directory(self, relative_path: str) -> DirectoryListing:
        """The direct children. Symlinks are listed as `link` and never followed."""

    def stat(self, relative_path: str) -> FileFacts: ...

    def open(self, relative_path: str) -> BinaryIO:
        """A regular file, read-only."""

    def local_path(self, relative_path: str) -> Path:
        """For FFmpeg argument lists. Never write to it."""


UnavailableReason = Literal["unknown", "missing", "offline", "denied", "changed", "unreadable"]


class ContentUnavailable(Exception):
    """No location of this content can be read right now. `reason` is that of the likeliest one."""

    def __init__(self, reason: UnavailableReason) -> None:
        super().__init__(reason)

        self.reason = reason


@dataclass(frozen=True)
class ContentHandle:
    """An available location of a content."""

    source: FileSource
    entry: Entry
    relative_path: str
    facts: FileFacts

    def open(self) -> BinaryIO:
        return self.source.open(self.relative_path)

    def local_path(self) -> Path:
        return self.source.local_path(self.relative_path)


# Queues follow-up work in the caller's transaction; must be safe to repeat for the same content.
ContentListener = Callable[[Session, Content, Entry], None]
