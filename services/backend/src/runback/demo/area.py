"""The one way for the demo commands to reach a file: a path that is proven to be part of the demo.

A command that changes files must never be able to reach recordings. So every path is checked when
it is asked for: demo mode, the demo marker, nothing outside the demo folder, no link anywhere on the
way, and no other disk or mount below it.
"""

import os
import stat
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from pydantic import ValidationError

from runback.core.config import Settings
from runback.demo.service import MARKER_NAME, DemoMarker
from runback.sources.mounts import MOUNT_INFO, writable_mounts


class DemoRefused(Exception):
    """A demo command does not run here. Nothing was changed."""


def require_demo_mode(settings: Settings) -> None:
    if settings.mode != "demo" or settings.host_sources:
        raise DemoRefused("This only works on a demo library, never on your own recordings.")


@dataclass(frozen=True)
class DemoArea:
    settings: Settings
    mount_info: Path = MOUNT_INFO

    @classmethod
    def open(cls, settings: Settings, mount_info: Path = MOUNT_INFO) -> "DemoArea":
        area = cls(settings, mount_info)
        area.check()

        return area

    @property
    def root(self) -> Path:
        return self.settings.sources_root

    def check(self) -> None:
        require_demo_mode(self.settings)

        if self.root.is_symlink() or not self.root.is_dir():
            raise DemoRefused("The demo folder is missing or is a link.")

        self._check_marker()
        root = self.root.resolve()
        mounts = writable_mounts(root, self.mount_info.read_text("utf-8", "surrogateescape"))

        if any(mount != root for mount in mounts):
            raise DemoRefused("Something else is mounted inside the demo folder.")

    def path(self, relative: str) -> Path:
        """The full path of `relative`, which may not exist yet."""
        self.check()
        parts = PurePosixPath(relative).parts

        if not parts or PurePosixPath(relative).is_absolute() or ".." in parts:
            raise DemoRefused("That path is not inside the demo folder.")

        device = self.root.stat().st_dev
        path = self.root

        for part in parts:
            path = path / part

            try:
                facts = os.lstat(path)
            except FileNotFoundError:
                continue

            if stat.S_ISLNK(facts.st_mode):
                raise DemoRefused("There is a link in the demo folder, and the demo follows none.")

            if facts.st_dev != device:
                raise DemoRefused("That path is on another disk than the demo folder.")

        return path

    def children(self, relative: str) -> list[str]:
        """The names in a folder, each checked. Refuses when one of them is a link."""
        folder = self.path(relative)
        names = sorted(child.name for child in folder.iterdir())

        for name in names:
            self.path(f"{relative}/{name}")

        return names

    def files_below(self, relative: str) -> list[str]:
        """Every file in the folder, relative to it. Refuses on a link anywhere below."""
        found: list[str] = []

        for name in self.children(relative):
            path = self.path(f"{relative}/{name}")

            if path.is_dir():
                found += [f"{name}/{child}" for child in self.files_below(f"{relative}/{name}")]
            elif path.is_file():
                found.append(name)

        return found

    def _check_marker(self) -> None:
        marker_file = self.root / MARKER_NAME

        try:
            if not stat.S_ISREG(os.lstat(marker_file).st_mode):
                raise DemoRefused("The demo marker is not an ordinary file.")

            marker = DemoMarker.model_validate_json(marker_file.read_bytes())
        except FileNotFoundError as error:
            raise DemoRefused("This folder has no demo marker: it is not the demo library.") from error
        except ValidationError as error:
            raise DemoRefused("The demo marker is damaged.") from error

        if marker.library != self.settings.demo_library:
            raise DemoRefused(f"The folder holds the {marker.library} demo library, not the one set.")
