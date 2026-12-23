"""A `FileSource` for a folder that is mounted on this machine, SMB mounts included."""

import errno
import os
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO

from runback.core.paths import UnsafePath, resolve_inside
from runback.sources.contracts import (
    DirectoryListing,
    FileErrorCode,
    FileFacts,
    FileKind,
    FileSourceError,
    ListedEntry,
    ListingError,
    RootState,
    RootStatus,
)

DENIED_ERRORS = frozenset({errno.EACCES, errno.EPERM})
MISSING_ERRORS = frozenset({errno.ENOENT, errno.ENOTDIR})


class LocalFileSource:
    def __init__(self, root: Path) -> None:
        self._root = root

    def check(self, dataset_path: str) -> RootStatus:
        try:
            path = self._resolve(dataset_path)
            facts = path.stat()

            with os.scandir(path) as children:
                is_empty = next(children, None) is None
        except FileSourceError:
            return RootStatus("denied", {"error": "unsafe"})
        except OSError as error:
            # Everything but a refusal counts as offline: a mount can fail in many ways, and none of
            # them says that files were deleted.
            state: RootState = "denied" if error.errno in DENIED_ERRORS else "offline"
            return RootStatus(state, {"error": _errno_name(error)})

        evidence = {
            "device": facts.st_dev,
            "inode": facts.st_ino,
            "is_mount": path.is_mount(),
            "is_empty": is_empty,
        }

        return RootStatus("unverified" if is_empty else "healthy", evidence)

    def list_directory(self, relative_path: str) -> DirectoryListing:
        entries: list[ListedEntry] = []
        errors: list[ListingError] = []

        try:
            with os.scandir(self._resolve(relative_path)) as children:
                for child in children:
                    child_path = f"{relative_path}/{child.name}" if relative_path else child.name

                    try:
                        facts = _facts(child.stat(follow_symlinks=False))
                    except OSError as error:
                        # One unreadable file must not hide its neighbours.
                        errors.append(ListingError(child_path, _error_code(error)))
                        continue

                    entries.append(ListedEntry(child.name, child_path, facts))
        except FileSourceError as error:
            return DirectoryListing((), complete=False, errors=(ListingError(relative_path, error.code),))
        except OSError as error:
            errors.append(ListingError(relative_path, _error_code(error)))
            return DirectoryListing(tuple(entries), complete=False, errors=tuple(errors))

        return DirectoryListing(tuple(entries), complete=True, errors=tuple(errors))

    def stat(self, relative_path: str) -> FileFacts:
        path = self._resolve(relative_path)

        try:
            return _facts(path.stat())
        except OSError as error:
            raise FileSourceError(_error_code(error), relative_path) from error

    def open(self, relative_path: str) -> BinaryIO:
        path = self._resolve(relative_path)

        # O_NOFOLLOW: the path is resolved, so a symlink here appeared after the check.
        # O_NONBLOCK: opening a named pipe would otherwise wait forever.
        flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK

        try:
            descriptor = os.open(path, flags)
        except OSError as error:
            raise FileSourceError(_error_code(error), relative_path) from error

        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            os.close(descriptor)
            raise FileSourceError("unreadable", relative_path)

        return os.fdopen(descriptor, "rb")

    def local_path(self, relative_path: str) -> Path:
        return self._resolve(relative_path)

    def _resolve(self, relative_path: str) -> Path:
        try:
            return resolve_inside(self._root, relative_path)
        except UnsafePath as error:
            raise FileSourceError("unsafe", relative_path) from error


def _facts(status: os.stat_result) -> FileFacts:
    try:
        modified_at = datetime.fromtimestamp(status.st_mtime, UTC)
    except (OverflowError, ValueError, OSError):
        modified_at = None

    return FileFacts(
        kind=_kind(status.st_mode),
        size_bytes=status.st_size,
        modified_at=modified_at,
        device=status.st_dev,
        inode=status.st_ino,
    )


def _kind(mode: int) -> FileKind:
    if stat.S_ISDIR(mode):
        return "directory"

    if stat.S_ISREG(mode):
        return "file"

    return "link" if stat.S_ISLNK(mode) else "special"


def _error_code(error: OSError) -> FileErrorCode:
    if error.errno in DENIED_ERRORS:
        return "denied"

    return "missing" if error.errno in MISSING_ERRORS else "unreadable"


def _errno_name(error: OSError) -> str:
    return errno.errorcode.get(error.errno or 0, "unknown")
