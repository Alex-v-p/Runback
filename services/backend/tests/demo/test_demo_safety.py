"""The findings of the safety review, DEMO-1 to DEMO-6: each of these tests failed before its fix."""

import os
import shutil
import tempfile
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from runback.core.config import get_settings
from runback.demo import service, states
from runback.demo.area import DemoArea
from runback.demo.proof import DemoRefused
from runback.demo.service import MARKER_NAME, DemoLibraryError, DemoShares, build_demo_library
from tests.conftest import FIXTURES
from tests.demo.volume import new_demo_volume

YEAR = "Recordings/2025"
STATES = ("away", "refused", "emptied", "swapped", "replaced")


class Stopped(BaseException):
    """Stands for a command that is killed."""


@pytest.fixture
def sources(stores: Path) -> Path:
    build_demo_library(new_demo_volume(stores / "sources"), FIXTURES, "mixed-smb")

    return stores / "sources"


def area(mounts: Path | None = None) -> DemoArea:
    return DemoArea.open(get_settings(), mounts) if mounts else DemoArea.open(get_settings())


def snapshot(folder: Path) -> dict[str, tuple]:
    found = {}

    for path in sorted(folder.rglob("*")):
        mode = path.lstat().st_mode
        data = path.read_bytes() if path.is_file() and not path.is_symlink() else None
        found[path.relative_to(folder).as_posix()] = (mode, data)

    return found


# ---------------------------------------------------------------- DEMO-1: the folder changes under it


def test_a_folder_that_appears_while_building_is_not_touched(stores: Path, monkeypatch):
    sources = new_demo_volume(stores / "sources")

    def build_while_a_share_is_mounted(_fixtures: Path, staging: Path, *_check: object) -> None:
        sources.rename(stores / "volume")
        sources.mkdir()
        (sources / "real.mp4").write_bytes(b"irreplaceable")

        for root in ("Recordings", "Recordings-Archive"):
            (staging / root).mkdir(parents=True)

    shares = DemoShares(("Recordings", "Recordings-Archive"), build_while_a_share_is_mounted)
    monkeypatch.setitem(service.DEMO_SHARES, "mixed-smb", shares)

    with pytest.raises(DemoLibraryError):
        build_demo_library(sources, FIXTURES, "mixed-smb")

    assert snapshot(sources).keys() == {"real.mp4"}


# ---------------------------------------------------------------- DEMO-2: what proves that it is ours


def test_an_empty_folder_is_not_taken_for_the_demo(stores: Path):
    with pytest.raises(DemoLibraryError):
        build_demo_library(stores / "sources", FIXTURES, "mixed-smb")

    assert list((stores / "sources").iterdir()) == []


def test_a_folder_named_like_a_share_is_not_adopted(sources: Path):
    shutil.rmtree(sources / "Recordings")
    (sources / MARKER_NAME).write_text(
        (sources / MARKER_NAME).read_text().replace('"Recordings",', ""), encoding="utf-8"
    )
    (sources / "Recordings").mkdir()
    (sources / "Recordings" / "real.mp4").write_bytes(b"irreplaceable")
    before = snapshot(sources)

    with pytest.raises(DemoLibraryError):
        build_demo_library(sources, FIXTURES, "mixed-smb")

    assert snapshot(sources) == before


def test_a_copied_marker_is_not_enough(sources: Path, stores: Path):
    shutil.rmtree(stores / "demo_state")
    (stores / "demo_state").mkdir()
    before = snapshot(sources)

    assert states.main(["replaced"]) == 1
    assert snapshot(sources) == before


@pytest.fixture
def other_disk() -> Iterator[Path]:
    """A folder on another file system than the tests' own: in a container /dev/shm is one."""
    with tempfile.TemporaryDirectory(dir="/dev/shm") as folder:
        yield Path(folder)


def test_a_folder_on_another_disk_is_refused(sources: Path, stores: Path, other_disk: Path, monkeypatch):
    if other_disk.stat().st_dev == sources.stat().st_dev:
        pytest.skip("No second file system here")

    shutil.copytree(stores / "demo_state", other_disk, dirs_exist_ok=True)
    monkeypatch.setenv("RUNBACK_DEMO_STATE_DIR", str(other_disk))
    get_settings.cache_clear()
    before = snapshot(sources)

    assert states.main(["replaced"]) == 1
    assert snapshot(sources) == before


@pytest.mark.parametrize(
    "mounts",
    [
        "{root} rw - ext4 /dev/sda rw\n37 36 98:1 / {root} rw - ext4 /dev/sdb rw",
        "{root} rw - cifs //nas/share rw",
        "{root}/Recordings ro - ext4 /dev/sda ro",
    ],
    ids=["mounted over", "network share", "read-only mount inside"],
)
def test_mounts_that_do_not_fit_are_refused(sources: Path, tmp_path: Path, mounts: str):
    mount_info = tmp_path / "mountinfo"
    mount_info.write_text("36 35 98:0 / " + mounts.format(root=sources.resolve()) + "\n")

    with pytest.raises(DemoRefused):
        area(mount_info)


# ---------------------------------------------------------------- DEMO-3: never lose an original


def test_a_second_command_waits_outside(sources: Path, monkeypatch):
    before = snapshot(sources)
    opened = area()
    first_is_working = threading.Event()
    second_is_done = threading.Event()
    mkdir = Path.mkdir

    def slow_mkdir(path: Path, *args: object, **kwargs: object) -> None:
        # The moment between "no year is changed" and the journal that says one is.
        if path.name == states.ASIDE and threading.current_thread() is not threading.main_thread():
            first_is_working.set()
            second_is_done.wait(10)

        mkdir(path, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "mkdir", slow_mkdir)
    first = threading.Thread(target=states.change_year, args=(opened, "emptied", "Recordings/2024"))
    first.start()
    first_is_working.wait(10)

    try:
        with pytest.raises(DemoRefused):
            states.change_year(area(), "emptied", YEAR)
    finally:
        second_is_done.set()
        first.join()

    states.restore(area())

    assert snapshot(sources) == before


def test_restore_deletes_nothing_that_it_did_not_put_back(sources: Path):
    states.change_year(area(), "emptied", YEAR)
    stranger = sources / states.ASIDE / YEAR / "stranger.mp4"
    stranger.write_bytes(b"not in the journal")

    with pytest.raises(DemoRefused):
        states.restore(area())

    assert stranger.read_bytes() == b"not in the journal"


def test_restore_checks_what_it_puts_back(sources: Path):
    states.change_year(area(), "replaced", YEAR)
    original = next(path for path in (sources / states.ASIDE / YEAR).rglob("*") if path.is_file())
    original.write_bytes(b"altered")
    before = snapshot(sources / YEAR)

    with pytest.raises(DemoRefused):
        states.restore(area())

    assert snapshot(sources / YEAR) == before
    assert original.read_bytes() == b"altered"


def stop_at_step(monkeypatch: pytest.MonkeyPatch, step: int, command: Callable[[], object]) -> bool:
    """Runs the command and kills it before its n-th change. False when it has fewer."""
    taken = 0

    def counted(real: Callable) -> Callable:
        def change(path: Path, *args: object, **kwargs: object) -> object:
            nonlocal taken
            mode = args[0] if args else kwargs.get("mode", "r")

            if real.__name__ == "open" and "x" not in str(mode):
                return real(path, *args, **kwargs)

            if taken == step:
                raise Stopped

            taken += 1
            return real(path, *args, **kwargs)

        return change

    with monkeypatch.context() as patched:
        for name in ("rename", "replace", "chmod", "mkdir", "unlink", "rmdir", "open"):
            patched.setattr(Path, name, counted(getattr(Path, name)))

        try:
            command()
        except Stopped:
            return True

    return False


@pytest.mark.parametrize("state", STATES)
def test_a_change_stopped_at_any_step_is_undone(sources: Path, monkeypatch, state: states.State):
    before = snapshot(sources)
    step = 0

    while stop_at_step(monkeypatch, step, lambda: states.change_year(area(), state, YEAR)):
        states.restore(area())

        assert snapshot(sources) == before, f"stopped at step {step}"
        step += 1

    assert step > 3


@pytest.mark.parametrize("state", STATES)
def test_a_restore_stopped_at_any_step_is_finished(sources: Path, monkeypatch, state: states.State):
    before = snapshot(sources)
    step = 0

    while True:
        states.change_year(area(), state, YEAR)
        was_stopped = stop_at_step(monkeypatch, step, lambda: states.restore(area()))
        states.restore(area())

        assert snapshot(sources) == before, f"stopped at step {step}"

        if not was_stopped:
            break

        step += 1


def test_the_next_command_undoes_a_stopped_one_first(sources: Path, monkeypatch):
    before = snapshot(sources)
    stop_at_step(monkeypatch, 8, lambda: states.change_year(area(), "replaced", YEAR))

    states.change_year(area(), "away", YEAR)
    states.restore(area())

    assert snapshot(sources) == before


# ---------------------------------------------------------------- DEMO-4 and 6


@pytest.mark.parametrize("state", ["emptied", "replaced"])
def test_restore_overwrites_nothing_that_appeared_meanwhile(sources: Path, state: states.State):
    states.change_year(area(), state, YEAR)
    name = next(path for path in (sources / states.ASIDE / YEAR).rglob("*") if path.is_file())
    appeared = sources / YEAR / name.relative_to(sources / states.ASIDE / YEAR)
    appeared.parent.mkdir(parents=True, exist_ok=True)
    appeared.write_bytes(b"appeared meanwhile")

    with pytest.raises(DemoRefused):
        states.restore(area())

    assert appeared.read_bytes() == b"appeared meanwhile"


def test_a_damaged_journal_is_reported_plainly(sources: Path):
    states.change_year(area(), "emptied", YEAR)
    (sources / states.JOURNAL).write_text("{")

    assert states.main(["restore"]) == 1


def test_a_year_with_its_own_other_disk_folder_can_be_swapped_and_restored(sources: Path):
    (sources / YEAR / "Another disk").mkdir()
    (sources / YEAR / "Another disk" / "own.txt").write_bytes(b"was there before")
    before = snapshot(sources)

    states.change_year(area(), "swapped", YEAR)
    states.restore(area())

    assert snapshot(sources) == before


def test_the_installation_number_is_outside_the_library(sources: Path, stores: Path):
    number = (stores / "demo_state" / "id").read_text().strip()

    assert number in (sources / MARKER_NAME).read_text()
    assert not any(os.fsencode(number) in path.name.encode() for path in sources.rglob("*"))
