"""Resolving a stored relative path inside its root, without ever leaving it."""

from pathlib import Path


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
