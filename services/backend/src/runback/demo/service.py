"""Builds the demo library: the bundled synthetic shares, copied to an empty sources volume.

This is the only code that writes below a sources root. It therefore works in demo mode only, and
only in a folder that is empty or that it filled itself: never in a folder with recordings.

The marker it leaves also tells the API and the worker whether they see the demo or real recordings.
"""

import json
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ValidationError

from runback.core.config import DemoLibrary, Settings
from runback.core.errors import StartupRefused
from runback.demo.edge_cases_documents import add_documents_and_images
from runback.demo.edge_cases_video import EdgeCaseError, build_edge_case_videos
from runback.demo.large_library import ROOTS as LARGE_ROOTS
from runback.demo.large_library import plan_large_library, write_files

# Next to the share roots, never inside one, so the library does not show them.
MARKER_NAME = ".runback-demo.json"
NEW_MARKER_NAME = f"{MARKER_NAME}.new"
STAGING_NAME = ".runback-demo-staging"


class DemoLibraryError(Exception):
    pass


class DemoMarker(BaseModel):
    """Proof that the demo builder filled this folder, with which library, and which roots are finished."""

    format: int = 1
    library: DemoLibrary
    roots: list[str] = []


@dataclass(frozen=True)
class DemoShares:
    roots: tuple[str, ...]
    build: Callable[[Path, Path], None]


def build_demo_library(sources_root: Path, fixtures: Path, library: DemoLibrary) -> list[str]:
    """Adds the share roots that are not there yet and returns their names.

    Safe to repeat and to interrupt: a root is built in a staging folder and appears in one rename.
    A folder that holds another demo library is refused: one stack shows one library.
    """
    _refuse_links(sources_root, DEMO_SHARES[library].roots)
    marker = _read_marker(sources_root, library)
    shares = DEMO_SHARES[library]
    staging = sources_root / STAGING_NAME
    added: list[str] = []

    # The marker comes first: after an interruption it shows that the leftovers are ours.
    _write_marker(sources_root, marker)
    _recover_from_interruption(sources_root, marker, staging)

    if all(root in marker.roots and (sources_root / root).is_dir() for root in shares.roots):
        return added

    shares.build(fixtures, staging)

    for root in shares.roots:
        if (sources_root / root).is_dir():
            continue

        (staging / root).rename(sources_root / root)
        marker.roots = sorted({*marker.roots, root})
        _write_marker(sources_root, marker)
        added.append(root)

    shutil.rmtree(staging)

    return added


def _refuse_links(sources_root: Path, roots: tuple[str, ...]) -> None:
    """The builder writes and removes under these names; through a link that would be somewhere else."""
    names = (MARKER_NAME, NEW_MARKER_NAME, STAGING_NAME, *roots)

    for path in (sources_root, *(sources_root / name for name in names)):
        if path.is_symlink():
            raise DemoLibraryError(f"{path} is a link; nothing was changed")


def ensure_sources_match_mode(settings: Settings) -> None:
    """Refuses to start a demo on real recordings, or a real library on the demo or on nothing."""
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


def _build_mixed_smb(fixtures: Path, staging: Path) -> None:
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


def _build_signal_ridge(fixtures: Path, staging: Path) -> None:
    generated = fixtures / "generated"

    for folder in ("source", "derived"):
        target = staging / "Signal-Ridge" / folder
        target.mkdir(parents=True)

        # Only the videos: the manifest next to them holds the expected answers.
        for video in sorted((generated / folder).glob("*.mp4")):
            shutil.copyfile(video, target / video.name)


def _build_edge_cases(_fixtures: Path, staging: Path) -> None:
    try:
        build_edge_case_videos(staging)
    except EdgeCaseError as error:
        raise DemoLibraryError(str(error)) from error

    add_documents_and_images(staging)


def _build_large(_fixtures: Path, staging: Path) -> None:
    try:
        write_files(staging, plan_large_library())
    except EdgeCaseError as error:
        raise DemoLibraryError(str(error)) from error


DEMO_SHARES: dict[DemoLibrary, DemoShares] = {
    "mixed-smb": DemoShares(("Recordings", "Recordings-Archive"), _build_mixed_smb),
    "signal-ridge": DemoShares(("Signal-Ridge",), _build_signal_ridge),
    "edge-cases": DemoShares(("Recordings", "Recordings-Archive"), _build_edge_cases),
    "large": DemoShares(LARGE_ROOTS, _build_large),
}


def _read_marker(sources_root: Path, library: DemoLibrary) -> DemoMarker:
    if not sources_root.is_dir():
        raise DemoLibraryError(f"{sources_root} does not exist")

    marker_file = sources_root / MARKER_NAME

    if marker_file.is_file():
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

    # A half-written marker is what an interruption at the very start leaves behind.
    if any(path.name != NEW_MARKER_NAME for path in sources_root.iterdir()):
        raise DemoLibraryError(f"{sources_root} holds files that are not from the demo; nothing was changed")

    return DemoMarker(library=library)


def _write_marker(sources_root: Path, marker: DemoMarker) -> None:
    temporary = sources_root / NEW_MARKER_NAME
    temporary.write_text(json.dumps(marker.model_dump(), indent=2) + "\n", encoding="utf-8")
    temporary.replace(sources_root / MARKER_NAME)


def _recover_from_interruption(sources_root: Path, marker: DemoMarker, staging: Path) -> None:
    if staging.is_dir():
        shutil.rmtree(staging)

    # Renamed just before an interruption, so complete, but not yet in the marker.
    for root in DEMO_SHARES[marker.library].roots:
        if (sources_root / root).is_dir() and root not in marker.roots:
            marker.roots = sorted({*marker.roots, root})
