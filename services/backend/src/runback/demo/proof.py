"""What has to be true before the demo writes anything below the sources folder.

Neither an empty folder nor a marker proves that a folder is the demo's own: an empty folder can be a
share that is not connected, and a marker can be copied. So there has to be all of this:

- For a new library: the file that the image puts into a new demo volume. A mounted share hides it.
- Afterwards: the marker, with the number of this installation, which is also kept in the demo's
  state folder in the store of saved files, outside the library.
- Always: the folder is on the same file system as that state folder, as two Docker volumes are, it is
  no network share, and nothing else is mounted in it.

All of it is checked before the first write and again before each change. A limit: the commands for
a year name their files by path, so this cannot stop another program that writes into the demo volume
between a check and a change. In the Compose stack there is none.
"""

import fcntl
import os
import secrets
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from runback.sources.mounts import OCTAL_ESCAPE

# Comes with a new demo volume (services/backend/Dockerfile). The builder removes it once the marker is there.
SEED_NAME = ".runback-demo-volume"
STATE_FOLDER = "demo-installation"
ID_NAME = "id"
LOCK_NAME = "lock"

NETWORK_FILE_SYSTEMS = ("cifs", "smb3", "smbfs", "nfs", "nfs4", "9p", "ceph")


class DemoRefused(Exception):
    """A demo command does not run here. Nothing was changed."""


class Installation:
    """The number of this demo installation, and the lock that lets one demo command work at a time."""

    def __init__(self, saved_dir: Path) -> None:
        self.saved_dir = saved_dir
        self.folder = saved_dir / STATE_FOLDER

    def read(self) -> str | None:
        try:
            return (self.folder / ID_NAME).read_text(encoding="ascii").strip() or None
        except FileNotFoundError:
            return None

    def create(self) -> str:
        """Call it under the lock."""
        number = secrets.token_hex(16)
        temporary = self.folder / f"{ID_NAME}.new"
        temporary.write_text(number + "\n", encoding="ascii")
        temporary.replace(self.folder / ID_NAME)

        return number

    @contextmanager
    def locked(self) -> Iterator[None]:
        if not self.saved_dir.is_dir():
            raise DemoRefused(f"The store of saved files, {self.saved_dir}, is missing.")

        self.folder.mkdir(exist_ok=True)

        if self.folder.is_symlink():
            raise DemoRefused("The demo's state folder is a link.")

        descriptor = os.open(self.folder / LOCK_NAME, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)

        try:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise DemoRefused("Another demo command is running. Try again when it is done.") from error

            yield
        finally:
            os.close(descriptor)


def folder_identity(sources_root: Path, saved_dir: Path, mount_info: Path) -> tuple[int, int]:
    """Device and file number of the sources folder, after proving that it can be the demo's."""
    try:
        facts = os.lstat(sources_root)
        saved = saved_dir.stat()
    except FileNotFoundError as error:
        raise DemoRefused("The demo folder or the store of saved files is missing.") from error

    if not stat.S_ISDIR(facts.st_mode):
        raise DemoRefused("The demo folder is a link or no folder.")

    if facts.st_dev != saved.st_dev:
        raise DemoRefused("The demo folder is not on the disk of the demo's own volumes.")

    _check_mounts(sources_root.resolve(), mount_info.read_text("utf-8", "surrogateescape"))

    return facts.st_dev, facts.st_ino


def _check_mounts(root: Path, mount_info: str) -> None:
    at_root = 0
    covering: tuple[int, str] = (-1, "")

    for line in mount_info.splitlines():
        # "36 35 98:0 /root /mount/point rw master:1 - ext3 /dev/sda rw": see `sources.mounts`.
        mount_fields, separator, file_system_fields = line.partition(" - ")
        fields = mount_fields.split(" ")

        if not separator or len(fields) < 6:
            continue

        mount_point = Path(OCTAL_ESCAPE.sub(lambda found: chr(int(found.group(1), 8)), fields[4]))

        if mount_point == root:
            at_root += 1
        elif mount_point.is_relative_to(root):
            raise DemoRefused("Something else is mounted inside the demo folder.")

        # The deepest mount above the folder, or on it, is the one that holds it.
        if root.is_relative_to(mount_point) and len(mount_point.parts) >= covering[0]:
            covering = (len(mount_point.parts), file_system_fields.split(" ")[0])

    if at_root > 1:
        raise DemoRefused("Something is mounted over the demo folder.")

    if covering[1] in NETWORK_FILE_SYSTEMS or covering[1].startswith("fuse"):
        raise DemoRefused("The demo folder is on a network share.")
