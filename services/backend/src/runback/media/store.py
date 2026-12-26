"""Moving finished files from a job's scratch space into a store, whole or not at all."""

import os
import re
import shutil
from pathlib import Path

from runback.core.config import get_settings
from runback.core.ids import new_id
from runback.core.paths import resolve_inside
from runback.jobs.watch import copy_with_signs
from runback.media.contracts import MediaToolError
from runback.media.models import AssetStore

PARTIAL_SUFFIX = ".partial"
UUID_PATTERN = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
# Left free, so that the database and the logs on the same disk keep working.
RESERVED_BYTES = 512 * 1024**2


def store_root(store: AssetStore) -> Path:
    settings = get_settings()

    return settings.derived_dir if store == "derived" else settings.cache_dir


def free_bytes(root: Path) -> int:
    """What the app may still use."""
    return max(shutil.disk_usage(root).free - RESERVED_BYTES, 0)


def ensure_space(root: Path, needed_bytes: int) -> None:
    if needed_bytes > free_bytes(root):
        raise no_space()


def no_space() -> MediaToolError:
    return MediaToolError("no_space", "There is not enough free space for the app's own files.")


def promote(finished: Path, root: Path, folder: str, name: str) -> str:
    """Copies a finished file into a store and returns its path there.

    Each version gets its own file name, so whoever is reading the old one is not disturbed.
    """
    ensure_space(root, finished.stat().st_size)

    relative_path = f"{folder}/{name}-{new_id()}{finished.suffix}"
    target = resolve_inside(root, relative_path)
    partial = target.with_name(target.name + PARTIAL_SUFFIX)
    target.parent.mkdir(parents=True, exist_ok=True)

    try:
        # Scratch space is another volume, so a rename alone would not do.
        with finished.open("rb") as source, partial.open("xb") as copy:
            copy_with_signs(source, copy)
            copy.flush()
            os.fsync(copy.fileno())

        partial.replace(target)
    except OSError as error:
        partial.unlink(missing_ok=True)
        raise MediaToolError("no_space", "The app could not write to its own files.") from error

    return relative_path


def remove_older_versions(root: Path, relative_path: str) -> None:
    """Removes what earlier runs left for the same name. Call it after the new path is committed.

    Only for files that are made again at will, never for the saved store.
    """
    current = resolve_inside(root, relative_path)
    name = current.stem[: -len(str(new_id()))]
    # Exactly what `promote` writes for this name: another name can start the same way.
    version = re.compile(re.escape(name) + UUID_PATTERN + re.escape(current.suffix))

    for other in current.parent.iterdir():
        if other != current and version.fullmatch(other.name):
            other.unlink(missing_ok=True)


def find_file(root: Path, relative_path: str | None) -> Path | None:
    if relative_path is None:
        return None

    path = resolve_inside(root, relative_path)

    return path if path.is_file() else None
