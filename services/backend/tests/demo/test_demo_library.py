import json
from dataclasses import replace
from pathlib import Path

import pytest

from runback.core.config import Settings
from runback.core.errors import StartupRefused
from runback.demo import edge_cases_video, service
from runback.demo.__main__ import main
from runback.demo.service import (
    MARKER_NAME,
    DemoLibraryError,
    build_demo_library,
    ensure_sources_match_mode,
)
from tests.conftest import FIXTURES
from tests.demo.volume import new_demo_volume

ANSWER_KEYS = {"expected.json", "labels.json", "manifest.json"}


@pytest.fixture
def sources(stores: Path) -> Path:
    return new_demo_volume(stores / "sources")


def tree(sources: Path) -> dict[str, int | None]:
    """Relative path to file size, or None for a folder. Without the marker."""
    return {
        path.relative_to(sources).as_posix(): None if path.is_dir() else path.stat().st_size
        for path in sources.rglob("*")
        if path.name != MARKER_NAME
    }


def test_the_tree_matches_the_manifest(sources: Path):
    manifest = json.loads((FIXTURES / "mixed-smb" / "manifest.json").read_text(encoding="utf-8"))

    added = build_demo_library(sources, FIXTURES, "mixed-smb")

    assert added == ["Recordings", "Recordings-Archive"]
    assert tree(sources) == {
        **dict.fromkeys(manifest["directories"]),
        **{file["path"]: file["bytes"] for file in manifest["files"]},
    }


def test_signal_ridge_is_a_separate_root_with_videos_only(sources: Path):
    build_demo_library(sources, FIXTURES, "signal-ridge")

    files = [path for path in (sources / "Signal-Ridge").rglob("*") if path.is_file()]

    assert len(files) == 5
    assert {path.suffix for path in files} == {".mp4"}
    assert not ANSWER_KEYS & {path.name for path in sources.rglob("*")}


def test_edge_cases_have_several_games_and_years_in_both_roots(sources: Path, monkeypatch):
    # The long recording takes a while to make, and its length does not matter here.
    monkeypatch.setattr(
        edge_cases_video, "CLIPS", [replace(clip, seconds=2) for clip in edge_cases_video.CLIPS]
    )

    added = build_demo_library(sources, FIXTURES, "edge-cases")

    assert added == ["Recordings", "Recordings-Archive"]
    folders = {path.relative_to(sources).parts[:3] for path in sources.rglob("*") if path.is_file()}
    assert {(root, year) for root, year, _ in {parts for parts in folders if len(parts) == 3}} == {
        ("Recordings", "2024"),
        ("Recordings", "2025"),
        ("Recordings-Archive", "2022"),
        ("Recordings-Archive", "2023"),
    }
    assert len({game for _, _, game in {parts for parts in folders if len(parts) == 3}}) >= 3
    assert {".mp4", ".mkv", ".pdf", ".jpg"} <= {path.suffix for path in sources.rglob("*")}


def test_a_restart_changes_nothing(sources: Path):
    build_demo_library(sources, FIXTURES, "mixed-smb")
    before = {path: path.stat().st_mtime_ns for path in sources.rglob("*") if path.name != MARKER_NAME}

    assert build_demo_library(sources, FIXTURES, "mixed-smb") == []
    assert {path: path.stat().st_mtime_ns for path in before} == before


def test_another_library_is_refused_and_changes_nothing(sources: Path):
    build_demo_library(sources, FIXTURES, "mixed-smb")
    before = tree(sources)

    with pytest.raises(DemoLibraryError, match="mixed-smb"):
        build_demo_library(sources, FIXTURES, "signal-ridge")

    assert tree(sources) == before


@pytest.mark.parametrize("failing_rename", [1, 2])
def test_an_interrupted_build_is_finished_by_the_next_one(sources: Path, monkeypatch, failing_rename: int):
    renames = 0
    rename = Path.rename

    def interrupted_rename(path: Path, target: Path) -> Path:
        nonlocal renames
        renames += 1

        if renames == failing_rename:
            raise KeyboardInterrupt

        return rename(path, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", interrupted_rename)

        with pytest.raises(KeyboardInterrupt):
            build_demo_library(sources, FIXTURES, "mixed-smb")

    build_demo_library(sources, FIXTURES, "mixed-smb")
    interrupted_tree = tree(sources)

    fresh = sources.parent / "fresh"
    fresh.mkdir()
    build_demo_library(new_demo_volume(fresh), FIXTURES, "mixed-smb")

    assert interrupted_tree == tree(fresh)


def test_a_folder_with_other_files_is_never_touched(sources: Path):
    (sources / "Recordings").mkdir()
    (sources / "Recordings" / "real.mp4").write_bytes(b"irreplaceable")
    before = tree(sources)

    with pytest.raises(DemoLibraryError):
        build_demo_library(sources, FIXTURES, "mixed-smb")

    assert tree(sources) == before
    assert not (sources / MARKER_NAME).exists()


def test_nothing_is_built_for_a_real_library(sources: Path, monkeypatch):
    monkeypatch.setenv("RUNBACK_MODE", "real")
    monkeypatch.setattr(service, "build_demo_library", pytest.fail)

    assert main() == 0
    assert not (sources / MARKER_NAME).exists()
    assert not (sources / "Recordings").exists()


def test_a_demo_starts_on_its_own_library_only(sources: Path, monkeypatch):
    with pytest.raises(StartupRefused):
        ensure_sources_match_mode(Settings())

    build_demo_library(sources, FIXTURES, "signal-ridge")

    with pytest.raises(StartupRefused, match="signal-ridge"):
        ensure_sources_match_mode(Settings())

    monkeypatch.setenv("RUNBACK_DEMO_LIBRARY", "signal-ridge")
    ensure_sources_match_mode(Settings())


def test_a_real_library_starts_on_mounted_recordings_only(sources: Path, monkeypatch):
    monkeypatch.setenv("RUNBACK_MODE", "real")

    with pytest.raises(StartupRefused):
        ensure_sources_match_mode(Settings())

    # Empty is fine: a share that is offline must not stop the app.
    monkeypatch.setenv("RUNBACK_HOST_SOURCES", "true")
    ensure_sources_match_mode(Settings())

    (sources / MARKER_NAME).write_text("not JSON", encoding="utf-8")

    with pytest.raises(StartupRefused):
        ensure_sources_match_mode(Settings())


def test_a_real_library_refuses_a_sources_folder_that_does_not_exist(sources: Path, monkeypatch):
    monkeypatch.setenv("RUNBACK_MODE", "real")
    monkeypatch.setenv("RUNBACK_HOST_SOURCES", "true")
    # The folder itself, not the new demo volume that the fixture made of it.
    (sources / ".runback-demo-volume").unlink()
    sources.rmdir()

    with pytest.raises(StartupRefused, match="does not exist"):
        ensure_sources_match_mode(Settings())
