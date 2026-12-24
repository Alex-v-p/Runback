"""The one way for the demo commands to reach a file: a path that is proven to be part of the demo.

A command that changes files must never be able to reach recordings. So every path is checked when
it is asked for: demo mode, what `demo.proof` asks, the marker of this installation, nothing outside
the demo folder, and no link anywhere on the way.
"""

import os
import stat
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from pydantic import ValidationError

from runback.core.config import Settings
from runback.demo.proof import DemoRefused, Installation, folder_identity
from runback.demo.service import MARKER_NAME, DemoMarker
from runback.sources.mounts import MOUNT_INFO


def require_demo_mode(settings: Settings) -> None:
    if settings.mode != "demo" or settings.host_sources:
        raise DemoRefused("This only works on a demo library, never on your own recordings.")


@dataclass(frozen=True)
class DemoArea:
    settings: Settings
    mount_info: Path = MOUNT_INFO
    # Of the folder at the start: a later check refuses another one in its place.
    identity: tuple[int, int] | None = None

    @classmethod
    def open(cls, settings: Settings, mount_info: Path = MOUNT_INFO) -> "DemoArea":
        require_demo_mode(settings)
        identity = folder_identity(settings.sources_root, settings.demo_state_dir, mount_info)
        area = cls(settings, mount_info, identity)
        area.check()

        return area

    @property
    def root(self) -> Path:
        return self.settings.sources_root

    @property
    def installation(self) -> Installation:
        return Installation(self.settings.demo_state_dir)

    def check(self) -> None:
        require_demo_mode(self.settings)
        identity = folder_identity(self.root, self.settings.demo_state_dir, self.mount_info)

        if identity != self.identity:
            raise DemoRefused("The demo folder was replaced or mounted over.")

        self._check_marker()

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

        number = self.installation.read()

        if number is None or marker.installation != number:
            raise DemoRefused(
                "This demo library does not belong to this installation. Remove the stack with all its "
                "volumes and start again."
            )
