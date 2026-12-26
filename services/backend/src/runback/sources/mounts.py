"""Refuses to work on recordings that the app could change.

The code never writes below the sources root, but a real library also gets the guarantee of the
operating system: every mount there must be read-only. One read-only mount says nothing about another
mount inside it, such as a year folder that is a share of its own.
"""

import re
from pathlib import Path

from runback.core.config import Settings, get_settings
from runback.core.errors import StartupRefused
from runback.jobs.contracts import PermanentJobError

MOUNT_INFO = Path("/proc/self/mountinfo")

# mountinfo writes a space, tab, newline and backslash as an octal escape.
OCTAL_ESCAPE = re.compile(r"\\([0-7]{3})")


def ensure_sources_are_read_only(settings: Settings, mount_info: Path = MOUNT_INFO) -> None:
    """Only for a real library: the demo volume holds copies, and its tests change them."""
    if settings.mode != "real":
        return

    writable = writable_mounts(settings.sources_root, mount_info.read_text("utf-8", "surrogateescape"))

    if writable:
        folders = ", ".join(str(folder) for folder in writable)
        raise StartupRefused(
            f"Your recordings are mounted writable at {folders}. Runback only starts when it cannot "
            "change them: add read_only: true (or :ro) to that mount in your Compose file, for every "
            "year folder that is a mount of its own too, and start again."
        )


def require_read_only_sources() -> None:
    """For every job here that opens recordings, whatever the worker checked when it started."""
    try:
        ensure_sources_are_read_only(get_settings())
    except StartupRefused as refusal:
        raise PermanentJobError("sources_writable", str(refusal)) from refusal


def writable_mounts(sources_root: Path, mount_info: str) -> list[Path]:
    """The mount points at or below the sources root that accept writes."""
    root = sources_root.resolve()
    is_writable: dict[Path, bool] = {}

    for line in mount_info.splitlines():
        # "36 35 98:0 /root /mount/point rw,noatime master:1 - ext3 /dev/sda rw,errors=continue"
        mount_fields, separator, file_system_fields = line.partition(" - ")
        fields = mount_fields.split(" ")
        super_options = file_system_fields.split(" ")[-1].split(",")

        if not separator or len(fields) < 6:
            continue

        mount_point = Path(OCTAL_ESCAPE.sub(lambda found: chr(int(found.group(1), 8)), fields[4]))

        if mount_point.is_relative_to(root):
            # A later mount on the same folder covers the earlier one.
            is_writable[mount_point] = "ro" not in fields[5].split(",") and "ro" not in super_options

    return sorted(folder for folder, writable in is_writable.items() if writable)
