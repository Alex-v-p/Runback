"""A `FileSource` for a folder that is mounted on this machine, SMB mounts included.

A path is checked twice: when it is resolved, and again on what was really opened. In between, somebody
with access to the share could replace a folder by a link that leads elsewhere.
"""

import errno
import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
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


# O_NOFOLLOW: paths are resolved before they are opened, so a link here appeared after the check.
SAFE_FLAGS = os.O_CLOEXEC | os.O_NOFOLLOW


class LocalFileSource:
    """`mount` is the folder that nothing may lead out of, and the source is at `root_path` in it.

    Making one never fails: a source folder that leads out of the mount answers every call with an
    error, as an unreachable one does.
    """

    def __init__(self, mount: Path, root_path: str = "") -> None:
        self._mount = mount
        self._root_path = root_path

    def check(self, dataset_path: str) -> RootStatus:
        try:
            path = self._resolve(dataset_path)

            with self._opened(path, os.O_RDONLY | os.O_DIRECTORY, dataset_path) as descriptor:
                facts = os.fstat(descriptor)

                with os.scandir(descriptor) as children:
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
            path = self._resolve(relative_path)

            with (
                self._opened(path, os.O_RDONLY | os.O_DIRECTORY, relative_path) as descriptor,
                os.scandir(descriptor) as children,
            ):
                for child in children:
                    child_path = f"{relative_path}/{child.name}" if relative_path else child.name

                    try:
                        facts = _facts(child.stat(follow_symlinks=False))
                    except OSError as error:
                        # One unreadable file must not hide its neighbours.
                        errors.append(ListingError(child_path, _error_code(error), _listed_kind(child)))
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
            # O_PATH: the facts are readable without permission to read the file.
            with self._opened(path, os.O_PATH, relative_path) as descriptor:
                return _facts(os.fstat(descriptor))
        except OSError as error:
            raise FileSourceError(_error_code(error), relative_path) from error

    def open(self, relative_path: str) -> BinaryIO:
        path = self._resolve(relative_path)

        try:
            # O_NONBLOCK: opening a named pipe would otherwise wait forever.
            with self._opened(path, os.O_RDONLY | os.O_NONBLOCK, relative_path) as descriptor:
                if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                    raise FileSourceError("unreadable", relative_path)

                return os.fdopen(os.dup(descriptor), "rb")
        except OSError as error:
            raise FileSourceError(_error_code(error), relative_path) from error

    def local_path(self, relative_path: str) -> Path:
        """Checked now, not when the other program opens it: that gap cannot be closed from here."""
        return self._resolve(relative_path)

    @contextmanager
    def _opened(self, path: Path, flags: int, relative_path: str) -> Iterator[int]:
        """A descriptor of `path`, after checking that it is still inside the source."""
        descriptor = os.open(path, flags | SAFE_FLAGS)

        try:
            real_path = Path(f"/proc/self/fd/{descriptor}").readlink()

            if not real_path.is_relative_to(self._resolve("")):
                raise FileSourceError("unsafe", relative_path)

            yield descriptor
        finally:
            os.close(descriptor)

    def _resolve(self, relative_path: str) -> Path:
        try:
            return resolve_inside(resolve_inside(self._mount, self._root_path), relative_path)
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


def _listed_kind(child: os.DirEntry[str]) -> FileKind | None:
    """The kind as the folder lists it, which most file systems tell without looking at the child."""
    try:
        if child.is_symlink():
            return "link"

        if child.is_dir(follow_symlinks=False):
            return "directory"

        return "file" if child.is_file(follow_symlinks=False) else None
    except OSError:
        return None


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
