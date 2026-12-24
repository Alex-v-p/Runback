"""Builds the demo library: the bundled synthetic shares, copied to an empty sources volume.

The demo commands are the only code that writes below a sources root. They work in demo mode only,
and only where `demo.proof` shows that the folder is the demo's own.

The marker it leaves also tells the API and the worker whether they see the demo or real recordings.
"""

import json
import os
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ValidationError

from runback.core.config import DemoLibrary, Settings, get_settings
from runback.core.errors import StartupRefused
from runback.demo.edge_cases_documents import add_documents_and_images
from runback.demo.edge_cases_video import EdgeCaseError, build_edge_case_videos
from runback.demo.large_library import ROOTS as LARGE_ROOTS
from runback.demo.large_library import plan_large_library, write_files
from runback.demo.proof import SEED_NAME, DemoRefused, Installation, folder_identity
from runback.sources.mounts import MOUNT_INFO

# Next to the share roots, never inside one, so the library does not show them.
MARKER_NAME = ".runback-demo.json"
NEW_MARKER_NAME = f"{MARKER_NAME}.new"
STAGING_NAME = ".runback-demo-staging"


class DemoLibraryError(Exception):
    pass


class DemoMarker(BaseModel):
    """Says which library the demo builder put here and which roots are finished. See `demo.proof`."""

    format: int = 1
    library: DemoLibrary
    # The same number as in the demo's state folder. Missing in libraries of an older Runback.
    installation: str | None = None
    roots: list[str] = []
    # Roots that are about to be renamed into place, by their file number.
    staged: dict[str, int] = {}


@dataclass(frozen=True)
class DemoShares:
    roots: tuple[str, ...]
    # Fixtures, staging folder, and the check to repeat before each file.
    build: Callable[[Path, Path, Callable[[], None]], None]


def build_demo_library(
    sources_root: Path, fixtures: Path, library: DemoLibrary, mount_info: Path = MOUNT_INFO
) -> list[str]:
    """Adds the share roots that are not there yet and returns their names.

    Safe to repeat and to interrupt: a root is built in a staging folder and appears in one rename.
    A folder that holds another demo library is refused: one stack shows one library. A complete
    library is left alone; before anything is written, `demo.proof` has to hold.
    """
    shares = DEMO_SHARES[library]
    _refuse_links(sources_root, shares.roots)
    marker = _read_marker(sources_root, library)

    if marker is not None and _is_complete(sources_root, marker, shares):
        return []

    installation = Installation(get_settings().demo_state_dir)

    try:
        identity = folder_identity(sources_root, installation.folder, mount_info)

        with installation.locked(), _held(sources_root, identity) as held:

            def check() -> None:
                if folder_identity(sources_root, installation.folder, mount_info) != identity:
                    raise DemoRefused("The demo folder was replaced or mounted over while it was built.")

            return _Build(held, installation, library, check).run(fixtures, marker)
    except DemoRefused as refusal:
        raise DemoLibraryError(f"{refusal} Nothing more was changed in {sources_root}.") from refusal


@contextmanager
def _held(folder: Path, identity: tuple[int, int]) -> Iterator[Path]:
    """A path that keeps meaning this very folder, also when something is mounted over its name."""
    descriptor = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)

    try:
        facts = os.fstat(descriptor)

        if (facts.st_dev, facts.st_ino) != identity:
            raise DemoRefused("The demo folder was replaced while it was opened.")

        # With the number of this process, so that the programs it starts can use it too.
        yield Path(f"/proc/{os.getpid()}/fd/{descriptor}")
    finally:
        os.close(descriptor)


def _is_complete(sources_root: Path, marker: DemoMarker, shares: DemoShares) -> bool:
    has_every_root = all(root in marker.roots and (sources_root / root).is_dir() for root in shares.roots)

    return has_every_root and not (sources_root / STAGING_NAME).exists()


class _Build:
    """Writes below `held` only, and calls `check` before each change."""

    def __init__(
        self, held: Path, installation: Installation, library: DemoLibrary, check: Callable[[], None]
    ) -> None:
        self._held = held
        self._installation = installation
        self._library = library
        self._check = check
        self._has_marker = False

    def run(self, fixtures: Path, marker: DemoMarker | None) -> list[str]:
        shares = DEMO_SHARES[self._library]
        staging = self._held / STAGING_NAME
        marker = self._prove(marker)
        self._adopt_renamed_roots(marker, shares)

        if staging.is_dir():
            # Only ever what this builder generated: it is there only after the marker was written.
            self._check()
            shutil.rmtree(staging)

        missing = [root for root in shares.roots if not (self._held / root).is_dir()]

        if not missing:
            return []

        self._check()
        shares.build(fixtures, staging, self._check)

        for root in missing:
            # Noted first: after an interruption this tells our folder from one that somebody made.
            marker.staged[root] = (staging / root).stat().st_ino
            self._write_marker(marker)
            self._check()
            (staging / root).rename(self._held / root)
            marker.roots = sorted({*marker.roots, root})
            del marker.staged[root]
            self._write_marker(marker)

        self._check()
        shutil.rmtree(staging)

        return missing

    def _prove(self, marker: DemoMarker | None) -> DemoMarker:
        """The marker of this installation; on a new demo volume it is written first."""
        number = self._installation.read()

        if marker is not None:
            if number is None or marker.installation != number:
                raise DemoRefused(
                    "This demo library belongs to another installation, or was made by an older Runback. "
                    "Remove the stack with all its volumes and start again."
                )

            self._has_marker = True
            return marker

        names = {path.name for path in self._held.iterdir()} - {NEW_MARKER_NAME}

        if names != {SEED_NAME} or not (self._held / SEED_NAME).is_file():
            raise DemoRefused(
                "This is not a new demo volume: an empty or filled folder without the demo marker could be "
                "your own. For a demo, use the Compose stack and its own volume."
            )

        self._check()
        marker = DemoMarker(library=self._library, installation=number or self._installation.create())
        self._write_marker(marker)
        self._has_marker = True
        (self._held / SEED_NAME).unlink()

        return marker

    def _write_marker(self, marker: DemoMarker) -> None:
        self._check()

        # A marker that went away is never written again: the folder is not the one it was.
        if self._has_marker:
            on_disk = _read_marker(self._held, self._library)

            if on_disk is None or on_disk.installation != marker.installation:
                raise DemoRefused("The demo marker disappeared or changed.")

        temporary = self._held / NEW_MARKER_NAME
        temporary.unlink(missing_ok=True)

        with temporary.open("x", encoding="utf-8") as output:
            output.write(json.dumps(marker.model_dump(), indent=2) + "\n")

        temporary.replace(self._held / MARKER_NAME)

    def _adopt_renamed_roots(self, marker: DemoMarker, shares: DemoShares) -> None:
        """A root renamed just before an interruption is complete, but not yet in the marker."""
        for root in shares.roots:
            path = self._held / root

            if not path.exists() or root in marker.roots:
                continue

            if marker.staged.get(root) != path.stat().st_ino:
                raise DemoRefused(f"There is a folder {root} that the demo did not make.")

            marker.roots = sorted({*marker.roots, root})
            del marker.staged[root]
            self._write_marker(marker)


def _refuse_links(sources_root: Path, roots: tuple[str, ...]) -> None:
    """The builder writes and removes under these names; through a link that would be somewhere else."""
    names = (MARKER_NAME, NEW_MARKER_NAME, STAGING_NAME, *roots)

    for path in (sources_root, *(sources_root / name for name in names)):
        if path.is_symlink():
            raise DemoLibraryError(f"{path} is a link; nothing was changed")


def ensure_sources_match_mode(settings: Settings) -> None:
    """Refuses to start a demo on real recordings, or a real library on the demo or on nothing."""
    if settings.mode == "real" and _is_absent(settings.sources_root):
        raise StartupRefused(
            "RUNBACK_MODE is real, but the folder with your recordings does not exist. Check "
            "RUNBACK_SOURCES_PATH and start with ./scripts/up."
        )

    library = _marked_library(settings.sources_root)

    if settings.mode == "demo" and library != settings.demo_library:
        found = f"the {library} demo library" if library else "no demo library"
        raise StartupRefused(
            f"RUNBACK_MODE is demo and RUNBACK_DEMO_LIBRARY is {settings.demo_library}, but the sources "
            f"folder holds {found}. For your own recordings, set RUNBACK_MODE to real."
        )

    if settings.mode == "real" and (library is not None or not settings.host_sources):
        raise StartupRefused(
            "RUNBACK_MODE is real, but your recordings are not mounted. Set RUNBACK_SOURCES_PATH to "
            "their folder and start with ./scripts/up."
        )


def _is_absent(folder: Path) -> bool:
    """Only when the folder certainly is not there. A share that is offline or closed to us is another
    state, and must not stop a real library from starting."""
    try:
        return not stat.S_ISDIR(folder.stat().st_mode)
    except FileNotFoundError:
        return True
    except OSError:
        return False


def _marked_library(sources_root: Path) -> str | None:
    try:
        marker = (sources_root / MARKER_NAME).read_text(encoding="utf-8")
    except OSError:
        # No marker, or a share that is offline, which must not stop a real library from starting.
        return None

    try:
        return DemoMarker.model_validate_json(marker).library
    except ValidationError:
        return "damaged"


def _build_mixed_smb(fixtures: Path, staging: Path, _check: Callable[[], None]) -> None:
    # The bundled script checks every checksum and restores the empty folders that Git drops.
    script = fixtures / "mixed-smb" / "materialize.py"
    result = subprocess.run(
        [sys.executable, "-I", str(script), "--out", str(staging)],
        capture_output=True,
        text=True,
        check=False,
    )

    if result.returncode != 0:
        raise DemoLibraryError(f"materialize.py failed: {result.stderr.strip()[-500:]}")


def _build_signal_ridge(fixtures: Path, staging: Path, _check: Callable[[], None]) -> None:
    generated = fixtures / "generated"

    for folder in ("source", "derived"):
        target = staging / "Signal-Ridge" / folder
        target.mkdir(parents=True)

        # Only the videos: the manifest next to them holds the expected answers.
        for video in sorted((generated / folder).glob("*.mp4")):
            shutil.copyfile(video, target / video.name)


def _build_edge_cases(_fixtures: Path, staging: Path, _check: Callable[[], None]) -> None:
    try:
        build_edge_case_videos(staging)
    except EdgeCaseError as error:
        raise DemoLibraryError(str(error)) from error

    add_documents_and_images(staging)


def _build_large(_fixtures: Path, staging: Path, check: Callable[[], None]) -> None:
    try:
        write_files(staging, plan_large_library(), before_each=check)
    except EdgeCaseError as error:
        raise DemoLibraryError(str(error)) from error


DEMO_SHARES: dict[DemoLibrary, DemoShares] = {
    "mixed-smb": DemoShares(("Recordings", "Recordings-Archive"), _build_mixed_smb),
    "signal-ridge": DemoShares(("Signal-Ridge",), _build_signal_ridge),
    "edge-cases": DemoShares(("Recordings", "Recordings-Archive"), _build_edge_cases),
    "large": DemoShares(LARGE_ROOTS, _build_large),
}


def _read_marker(sources_root: Path, library: DemoLibrary) -> DemoMarker | None:
    """None when there is no marker. Another library and a damaged marker are refused."""
    if not sources_root.is_dir():
        raise DemoLibraryError(f"{sources_root} does not exist")

    marker_file = sources_root / MARKER_NAME

    if not marker_file.is_file():
        return None

    try:
        marker = DemoMarker.model_validate_json(marker_file.read_text(encoding="utf-8"))
    except ValidationError as error:
        raise DemoLibraryError(
            f"{marker_file} is damaged; remove this stack with all its volumes and start again"
        ) from error

    if marker.library != library:
        raise DemoLibraryError(
            f"{sources_root} holds the {marker.library} demo library, not {library}. "
            "Use another stack, or remove this one with its volumes first."
        )

    return marker
