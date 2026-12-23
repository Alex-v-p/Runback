import os
from pathlib import Path

import pytest

from runback.core.paths import resolve_inside
from runback.sources.contracts import FileSourceError
from runback.sources.local import LocalFileSource


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "share"
    (folder / "2024" / "Terraria").mkdir(parents=True)
    (folder / "2025").mkdir()
    (folder / "2024" / "Session 2.mp4").write_bytes(b"synthetic")
    (tmp_path / "outside.txt").write_text("private")

    return folder


@pytest.fixture
def source(root: Path) -> LocalFileSource:
    return LocalFileSource(root)


def test_a_folder_lists_its_direct_children(source: LocalFileSource):
    listing = source.list_directory("2024")

    assert listing.complete
    assert {(entry.relative_path, entry.facts.kind) for entry in listing.entries} == {
        ("2024/Terraria", "directory"),
        ("2024/Session 2.mp4", "file"),
    }


def test_a_file_can_be_read_but_not_written(source: LocalFileSource):
    assert source.stat("2024/Session 2.mp4").size_bytes == 9

    with source.open("2024/Session 2.mp4") as file:
        assert file.read() == b"synthetic"
        assert not file.writable()


@pytest.mark.parametrize(
    "path", ["../outside.txt", "/etc/passwd", "2024/../../outside.txt", "link", "links/outside.txt"]
)
def test_nothing_outside_the_root_can_be_reached(source: LocalFileSource, root: Path, path: str):
    (root / "link").symlink_to(root.parent / "outside.txt")
    (root / "links").symlink_to(root.parent)

    for use in (source.open, source.stat, source.local_path):
        with pytest.raises(FileSourceError) as failure:
            use(path)

        assert failure.value.code == "unsafe"

    listing = source.list_directory(path)
    assert (listing.complete, listing.entries) == (False, ())


def test_links_are_listed_as_links(source: LocalFileSource, root: Path):
    (root / "2025" / "loop").symlink_to(root)

    assert [entry.facts.kind for entry in source.list_directory("2025").entries] == ["link"]


def test_a_missing_folder_is_an_incomplete_listing_not_an_empty_one(source: LocalFileSource):
    listing = source.list_directory("2019")

    assert not listing.complete
    assert [error.code for error in listing.errors] == ["missing"]


def test_a_named_pipe_is_refused_without_waiting(source: LocalFileSource, root: Path):
    os.mkfifo(root / "pipe")

    with pytest.raises(FileSourceError):
        source.open("pipe")


def test_names_that_are_not_utf8_can_be_opened(source: LocalFileSource, root: Path):
    (Path(os.fsdecode(os.fsencode(root / "2025") + b"/caf\xe9.mp4"))).write_bytes(b"x")

    [entry] = source.list_directory("2025").entries

    with source.open(entry.relative_path) as file:
        assert file.read() == b"x"


def test_an_empty_folder_is_not_proof_of_a_healthy_dataset(source: LocalFileSource):
    assert source.check("2024").state == "healthy"
    assert source.check("2025").state == "unverified"
    assert source.check("2019").state == "offline"


def test_a_folder_without_permission_is_denied(source: LocalFileSource, root: Path):
    if os.geteuid() == 0:
        pytest.skip("root may read everything")

    (root / "2024").chmod(0)

    try:
        assert source.check("2024").state == "denied"
        assert [error.code for error in source.list_directory("2024").errors] == ["denied"]
    finally:
        (root / "2024").chmod(0o755)


def test_a_child_without_facts_keeps_the_kind_its_folder_lists(source: LocalFileSource, root: Path):
    if os.geteuid() == 0:
        pytest.skip("root may read everything")

    (root / "2024").chmod(0o644)

    try:
        listing = source.list_directory("2024")
    finally:
        (root / "2024").chmod(0o755)

    assert {(error.relative_path, error.code, error.kind) for error in listing.errors} == {
        ("2024/Terraria", "denied", "directory"),
        ("2024/Session 2.mp4", "denied", "file"),
    }


def test_a_folder_that_becomes_a_link_while_it_is_opened_is_refused(
    source: LocalFileSource, root: Path, monkeypatch: pytest.MonkeyPatch
):
    private = root.parent / "private"
    private.mkdir()
    (private / "Session 2.mp4").write_text("private")

    def resolve_and_swap(folder: Path, relative_path: str) -> Path:
        resolved = resolve_inside(folder, relative_path)

        if relative_path.startswith("2024") and not (root / "2024").is_symlink():
            (root / "2024").rename(root / "aside")
            (root / "2024").symlink_to(private)

        return resolved

    monkeypatch.setattr("runback.sources.local.resolve_inside", resolve_and_swap)

    with pytest.raises(FileSourceError) as failure:
        source.open("2024/Session 2.mp4")

    assert failure.value.code == "unsafe"


def test_a_source_that_leads_out_of_the_mount_is_denied(root: Path):
    (root / "2024" / "escape").symlink_to(root.parent)

    source = LocalFileSource(root / "2024", "escape")

    assert source.check("").state == "denied"
    assert not source.list_directory("").complete
