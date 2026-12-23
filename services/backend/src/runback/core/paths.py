"""Storing a relative path as text, and resolving it inside its root without ever leaving it."""

import os
import re
from pathlib import Path

# A byte that is not UTF-8 (a lone surrogate in Python), or a backslash that would read as such an escape.
NEEDS_ESCAPE = re.compile(r"[\udc80-\udcff]|\\(?=x[0-9a-f]{2})")


class UnsafePath(Exception):
    """The path would leave its root. The message holds no path: it may be shown to the owner."""


def resolve_inside(root: Path, relative_path: str) -> Path:
    """The real path of `relative_path` ('' is the root itself), which need not exist.

    Refuses absolute paths, `..` and symlinks that lead out of the root. Links that stay inside are
    fine. Names are data: a backslash or a leading dash is an ordinary character.
    """
    if "\0" in relative_path:
        raise UnsafePath("The path contains a NUL character.")

    if relative_path.startswith("/"):
        raise UnsafePath("The path is not relative.")

    if ".." in relative_path.split("/"):
        raise UnsafePath("The path contains a parent folder step.")

    real_root = root.resolve()

    try:
        real_path = (real_root / relative_path).resolve()
    except RuntimeError as error:
        raise UnsafePath("The path contains a symlink loop.") from error

    if not real_path.is_relative_to(real_root):
        raise UnsafePath("The path leads outside its root.")

    return real_path


def storable_path(relative_path: str) -> tuple[str, bytes | None]:
    """A path from the file system as PostgreSQL text, plus its exact bytes when the two differ.

    Bytes that are not UTF-8 become `\\xe9` and so on. Different paths always get different texts:
    a name that literally contains such an escape is escaped as well.
    """
    escaped = NEEDS_ESCAPE.sub(lambda found: f"\\x{os.fsencode(found.group())[0]:02x}", relative_path)

    return escaped, None if escaped == relative_path else os.fsencode(relative_path)
