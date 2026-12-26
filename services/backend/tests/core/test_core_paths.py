import os
from pathlib import Path

import pytest

from runback.core.paths import UnsafePath, resolve_inside, storable_path


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "share"
    (folder / "2024").mkdir(parents=True)
    (tmp_path / "share-secret").mkdir()

    return folder


@pytest.mark.parametrize("path", ["", "2024", "2024/not there yet.mp4", "..hidden", "a\\..\\b", "-rf"])
def test_paths_inside_the_root_resolve(root: Path, path: str):
    assert resolve_inside(root, path) == root / path


@pytest.mark.parametrize("path", ["..", "../share-secret", "2024/../../x", "2024/..", "/etc/passwd", "a\0b"])
def test_paths_that_could_leave_the_root_are_refused(root: Path, path: str):
    with pytest.raises(UnsafePath):
        resolve_inside(root, path)


def test_a_symlink_out_of_the_root_is_refused(root: Path):
    # The target shares the root's name as a prefix, which a comparison of strings would accept.
    (root / "escape").symlink_to(root.parent / "share-secret")

    with pytest.raises(UnsafePath):
        resolve_inside(root, "escape/file.mp4")


def test_a_symlink_inside_the_root_is_followed(root: Path):
    (root / "latest").symlink_to("2024")

    assert resolve_inside(root, "latest") == root / "2024"


def test_paths_that_are_not_utf_8_are_stored_without_colliding():
    paths = [
        os.fsdecode(name)
        for name in (b"caf\xe9/a.mp4", b"caf\xe8/a.mp4", b"caf\\xe9/a.mp4", b"caf\\x5cxe9/a.mp4")
    ]
    stored = [storable_path(path) for path in paths]

    assert stored[0] == ("caf\\xe9/a.mp4", b"caf\xe9/a.mp4")
    assert len({text for text, _ in stored}) == len(paths)
    assert [os.fsdecode(exact or b"") for _, exact in stored] == paths


def test_an_ordinary_path_is_stored_as_it_is():
    assert storable_path("Café/ses\\sion.mp4") == ("Café/ses\\sion.mp4", None)
