import stat
from pathlib import Path

import pytest

from runback.core.config import get_settings
from runback.demo import states
from runback.demo.area import DemoArea, DemoRefused
from runback.demo.service import MARKER_NAME, DemoLibraryError, build_demo_library
from tests.conftest import FIXTURES

YEAR = "Recordings/2025"


@pytest.fixture
def sources(stores: Path) -> Path:
    build_demo_library(stores / "sources", FIXTURES, "mixed-smb")

    return stores / "sources"


def snapshot(folder: Path) -> dict[str, tuple]:
    """Name, kind, rights, bytes and time of everything, to prove that nothing changed."""
    found = {}

    for path in sorted(folder.rglob("*")):
        facts = path.lstat()
        data = path.read_bytes() if stat.S_ISREG(facts.st_mode) else b""
        modified = facts.st_mtime_ns if data else 0
        found[path.relative_to(folder).as_posix()] = (facts.st_mode, data, modified)

    return found


def area() -> DemoArea:
    return DemoArea.open(get_settings())


@pytest.mark.parametrize("state", ["away", "refused", "emptied", "swapped", "replaced"])
def test_each_state_is_put_back_exactly(sources: Path, state: states.State):
    before = snapshot(sources)

    assert states.change_year(area(), state) == YEAR
    assert states.restore(area()) == YEAR

    assert snapshot(sources) == before
    assert states.restore(area()) is None


def test_the_states_change_what_they_say(sources: Path):
    year = sources / YEAR
    names = sorted(path.name for path in year.iterdir())
    files = {path: path.read_bytes() for path in year.rglob("*") if path.is_file()}

    states.change_year(area(), "away")
    assert not year.exists()
    states.restore(area())

    states.change_year(area(), "refused")
    assert stat.S_IMODE(year.stat().st_mode) == 0
    states.restore(area())

    states.change_year(area(), "emptied")
    assert list(year.iterdir()) == []
    states.restore(area())

    states.change_year(area(), "swapped")
    assert [path.name for path in year.iterdir()] == [states.OTHER_DISK]
    states.restore(area())

    states.change_year(area(), "replaced")
    assert sorted(path.name for path in year.iterdir()) == names
    assert all(path.read_bytes() != data for path, data in files.items())


def test_only_one_year_is_changed_at_a_time(sources: Path):
    states.change_year(area(), "emptied")

    with pytest.raises(DemoRefused):
        states.change_year(area(), "away", "Recordings-Archive/2020")


def test_an_interrupted_change_is_repaired(sources: Path, monkeypatch: pytest.MonkeyPatch):
    before = snapshot(sources)
    moved: list[Path] = []

    def stop_after_one(self: Path, target: Path) -> Path:
        if moved:
            raise KeyboardInterrupt

        moved.append(self)
        return self.replace(target)

    with monkeypatch.context() as patched:
        patched.setattr(Path, "rename", stop_after_one)

        with pytest.raises(KeyboardInterrupt):
            states.change_year(area(), "replaced")

    states.restore(area())

    assert snapshot(sources) == before


# ---------------------------------------------------------------- refusals


@pytest.mark.parametrize(
    "setting", [("RUNBACK_MODE", "real"), ("RUNBACK_HOST_SOURCES", "true")], ids=["real", "host folder"]
)
def test_nothing_runs_on_real_recordings(sources: Path, monkeypatch, setting: tuple[str, str]):
    before = snapshot(sources)
    monkeypatch.setenv(*setting)
    get_settings.cache_clear()

    assert states.main(["emptied"]) == 1
    assert snapshot(sources) == before


@pytest.mark.parametrize("marker", ["gone", "damaged", "other library", "link"])
def test_nothing_runs_without_the_demo_marker(sources: Path, tmp_path: Path, marker: str):
    marker_file = sources / MARKER_NAME
    proper = marker_file.read_text()
    marker_file.unlink()

    if marker == "damaged":
        marker_file.write_text("{")
    elif marker == "other library":
        marker_file.write_text(proper.replace("mixed-smb", "large"))
    elif marker == "link":
        (tmp_path / "marker.json").write_text(proper)
        marker_file.symlink_to(tmp_path / "marker.json")

    before = snapshot(sources)

    assert states.main(["away"]) == 1
    assert snapshot(sources) == before


def test_the_marker_is_looked_at_again_for_every_path(sources: Path):
    opened = area()
    (sources / MARKER_NAME).unlink()

    with pytest.raises(DemoRefused):
        opened.path(YEAR)


@pytest.mark.parametrize("year", ["../outside", "/etc", "Recordings/../..", "Recordings", "Other/2025"])
def test_only_a_year_of_a_demo_share_can_be_chosen(sources: Path, year: str):
    before = snapshot(sources)

    with pytest.raises(DemoRefused):
        states.change_year(area(), "emptied", year)

    assert snapshot(sources) == before


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    folder = tmp_path / "recordings"
    (folder / "2025").mkdir(parents=True)
    (folder / "2025" / "match.mp4").write_bytes(b"a recording that must stay as it is")

    return folder


@pytest.mark.parametrize("where", ["year", "inside the year", "share"])
@pytest.mark.parametrize("state", ["away", "refused", "emptied", "swapped", "replaced"])
def test_a_link_to_outside_is_never_followed(sources: Path, outside: Path, where: str, state):
    link = {
        "year": sources / "Recordings" / "2030",
        "inside the year": sources / YEAR / "elsewhere",
        "share": sources / "Recordings",
    }[where]

    if where == "share":
        (sources / "Recordings").rename(sources / "kept")

    link.symlink_to(outside / "2025" if where != "share" else outside)
    before = snapshot(outside)

    with pytest.raises(DemoRefused):
        states.change_year(area(), state, "Recordings/2030" if where == "year" else YEAR)

    assert snapshot(outside) == before


def test_a_journal_cannot_point_outside(sources: Path, outside: Path):
    (sources / states.ASIDE).mkdir()
    (sources / states.JOURNAL).write_text('{"state": "emptied", "year": "../recordings/2025"}')
    before = snapshot(outside)

    with pytest.raises(DemoRefused):
        states.restore(area())

    assert snapshot(outside) == before


def test_another_mount_inside_the_demo_folder_is_refused(sources: Path, tmp_path: Path):
    mounts = tmp_path / "mountinfo"
    mounts.write_text(f"36 35 98:0 / {sources.resolve()}/Recordings/2025 rw - cifs //nas/share rw\n")

    with pytest.raises(DemoRefused):
        DemoArea.open(get_settings(), mounts)


@pytest.mark.parametrize("name", [MARKER_NAME, f"{MARKER_NAME}.new", ".runback-demo-staging", "Recordings"])
def test_the_builder_writes_through_no_link(stores: Path, outside: Path, name: str):
    (stores / "sources" / name).symlink_to(outside)
    before = snapshot(outside)

    with pytest.raises(DemoLibraryError):
        build_demo_library(stores / "sources", FIXTURES, "mixed-smb")

    assert snapshot(outside) == before
