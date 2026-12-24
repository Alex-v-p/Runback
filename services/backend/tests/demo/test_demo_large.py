import json
import subprocess
from collections import Counter
from pathlib import Path

from runback.demo import large_library
from runback.demo.large_library import (
    LONGEST_NAME_BYTES,
    TOTAL_FILES,
    plan_large_library,
    write_files,
)
from runback.demo.service import build_demo_library
from tests.conftest import FIXTURES
from tests.demo.volume import new_demo_volume


def test_the_large_plan_has_the_cases_that_pages_need():
    files = plan_large_library()

    paths = [file.path for file in files]
    folders = Counter(path.rpartition("/")[0] for path in paths)
    copies = TOTAL_FILES - len({file.serial for file in files})

    assert len(files) == len(set(paths)) == TOTAL_FILES
    assert max(folders.values()) >= large_library.ONE_GAME_FOLDER_FILES
    assert copies == large_library.COPIED_VIDEOS
    assert {file.kind for file in files} == {"video", "picture", "pdf", "other"}
    assert {path.split("/")[0] for path in paths} == set(large_library.ROOTS)
    assert max(len(part.encode()) for path in paths for part in path.split("/")) <= LONGEST_NAME_BYTES


def test_the_large_plan_is_the_same_every_time():
    assert plan_large_library() == plan_large_library()


def test_the_large_library_is_small_on_disk_and_tells_the_truth_about_length_and_size(stores: Path):
    sources = new_demo_volume(stores / "sources")
    files = plan_large_library()

    build_demo_library(sources, FIXTURES, "large")

    written = [path for path in sources.rglob("*") if path.is_file() and not path.name.startswith(".")]
    assert len(written) == TOTAL_FILES
    assert sum(path.stat().st_size for path in written) < 10_000_000

    # One of each shape, as FFprobe sees it.
    one_of_each = {file.shape: file for file in files if file.shape is not None}

    for shape, file in one_of_each.items():
        found = probe(sources / file.path)

        assert abs(float(found["format"]["duration"]) - shape.seconds) < 1
        assert (found["streams"][0]["width"], found["streams"][0]["height"]) == (shape.width, shape.height)


def test_two_videos_of_one_shape_are_different_files_and_a_copy_is_the_same(tmp_path: Path):
    files = plan_large_library()
    shape = large_library.SHAPES[0]
    same_shape = [file for file in files if file.shape == shape]
    original = next(file for file in same_shape if sum(f.serial == file.serial for f in same_shape) == 2)
    copy = next(f for f in same_shape if f.serial == original.serial and f.path != original.path)
    other = next(f for f in same_shape if f.serial != original.serial)

    write_files(tmp_path, [original, copy, other])

    assert (tmp_path / original.path).read_bytes() == (tmp_path / copy.path).read_bytes()
    assert (tmp_path / original.path).read_bytes() != (tmp_path / other.path).read_bytes()


def probe(video: Path) -> dict:
    command = ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(video)]

    found: dict = json.loads(subprocess.run(command, capture_output=True, check=True).stdout)

    return found
