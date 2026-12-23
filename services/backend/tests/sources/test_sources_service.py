import os
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from runback.core import clock
from runback.sources.contracts import ContentUnavailable
from runback.sources.local import LocalFileSource
from runback.sources.models import Content, ContentMatch, Dataset, Entry, Source
from runback.sources.service import open_content

FOOTAGE = b"synthetic footage"


@pytest.fixture
def content(db: Session) -> Content:
    content = Content(media_kind="video", size_bytes=len(FOOTAGE), fingerprint="f", fingerprint_kind="full")
    db.add(content)
    db.flush()

    return content


@pytest.fixture
def add_location(db: Session, stores: Path, content: Content):
    """Puts the content in a share of its own and returns its three records."""

    def add(key: str) -> tuple[Source, Dataset, Entry]:
        (stores / "sources" / key).mkdir()
        (stores / "sources" / key / "run.mp4").write_bytes(FOOTAGE)

        source = Source(key=key, display_name=key, root_path=key, origin="configured", health="healthy")
        db.add(source)
        db.flush()

        dataset = Dataset(source_id=source.id, relative_path="", display_name=key, health="healthy")
        db.add(dataset)
        db.flush()

        facts = LocalFileSource(stores / "sources" / key).stat("run.mp4")
        entry = Entry(
            source_id=source.id,
            dataset_id=dataset.id,
            kind="file",
            size_bytes=facts.size_bytes,
            modified_at=facts.modified_at,
            name="run.mp4",
            relative_path="run.mp4",
            name_key="runmp4",
            sort_key="run.mp4",
            depth=1,
            content_id=content.id,
            last_seen_generation=1,
        )
        db.add(entry)
        db.flush()

        return source, dataset, entry

    return add


def test_an_exact_copy_stands_in_for_an_offline_one(db: Session, content: Content, add_location):
    first_source, _, _ = add_location("Recordings")
    _, _, second_entry = add_location("Recordings-Archive")
    first_source.health = "offline"
    db.flush()
    # As PostgreSQL returns it: the stored time must equal the time of the untouched file.
    db.expire(second_entry)

    handle = open_content(db, content.id)

    assert handle.entry is second_entry
    with handle.open() as file:
        assert file.read() == FOOTAGE


@pytest.mark.skipif(os.geteuid() == 0, reason="root may read everything")
def test_an_exact_copy_stands_in_for_an_unreadable_one(
    db: Session, content: Content, add_location, stores: Path
):
    add_location("Recordings")
    _, _, second_entry = add_location("Recordings-Archive")
    (stores / "sources" / "Recordings" / "run.mp4").chmod(0)
    db.flush()
    db.expire_all()

    assert open_content(db, content.id).entry is second_entry


def test_an_exact_copy_stands_in_for_a_source_that_leads_elsewhere(
    db: Session, content: Content, add_location, stores: Path
):
    first_source, _, _ = add_location("Recordings")
    _, _, second_entry = add_location("Recordings-Archive")
    (stores / "sources" / "Link").symlink_to(stores)
    first_source.root_path = "Link"
    db.flush()
    db.expire_all()

    assert open_content(db, content.id).entry is second_entry


def test_offline_is_not_reported_as_missing(db: Session, content: Content, add_location):
    _, dataset, _ = add_location("Recordings")
    _, _, missing_entry = add_location("Recordings-Archive")
    dataset.health = "offline"
    missing_entry.presence = "missing"
    db.flush()

    with pytest.raises(ContentUnavailable) as failure:
        open_content(db, content.id)

    assert failure.value.reason == "offline"


@pytest.mark.parametrize("replacement", [b"other", FOOTAGE[::-1]], ids=["another size", "the same size"])
def test_a_file_that_was_replaced_is_not_served(
    db: Session, content: Content, add_location, stores: Path, replacement: bytes
):
    _, _, entry = add_location("Recordings")
    file = stores / "sources" / "Recordings" / "run.mp4"
    file.write_bytes(replacement)
    later = file.stat().st_mtime + 60
    os.utime(file, (later, later))
    # As PostgreSQL returns it, not as this test wrote it.
    db.expire(entry)

    with pytest.raises(ContentUnavailable) as failure:
        open_content(db, content.id)

    assert failure.value.reason == "changed"


def test_a_removed_source_is_not_read(db: Session, content: Content, add_location):
    removed_source, _, _ = add_location("Recordings")
    removed_source.removed_at = clock.now()
    db.flush()

    with pytest.raises(ContentUnavailable):
        open_content(db, content.id)

    _, _, remaining_entry = add_location("Recordings-Archive")
    assert open_content(db, content.id).entry is remaining_entry


def test_an_unknown_content_is_unavailable(db: Session):
    with pytest.raises(ContentUnavailable):
        open_content(db, uuid4())


def test_only_a_missing_entry_gives_up_its_path(db: Session, content: Content, add_location):
    source, dataset, old_entry = add_location("Recordings")

    def add_entry_at_the_same_path() -> None:
        with db.begin_nested():
            db.add(
                Entry(
                    source_id=source.id,
                    dataset_id=dataset.id,
                    kind="file",
                    name=old_entry.name,
                    relative_path=old_entry.relative_path,
                    name_key=old_entry.name_key,
                    sort_key=old_entry.sort_key,
                    depth=1,
                    last_seen_generation=2,
                )
            )

    with pytest.raises(IntegrityError):
        add_entry_at_the_same_path()

    old_entry.presence = "missing"
    db.flush()

    add_entry_at_the_same_path()


def test_only_full_fingerprints_are_unique(db: Session):
    def add_content(fingerprint_kind: str) -> None:
        with db.begin_nested():
            db.add(
                Content(media_kind="video", size_bytes=1, fingerprint="f", fingerprint_kind=fingerprint_kind)
            )

    add_content("sampled")
    add_content("sampled")
    add_content("full")

    with pytest.raises(IntegrityError):
        add_content("full")


def test_a_pair_is_matched_once_in_either_order(db: Session, content: Content):
    other = Content(media_kind="video", size_bytes=1, fingerprint="g", fingerprint_kind="sampled")
    db.add(other)
    db.flush()

    db.add(
        ContentMatch(
            content_id=content.id, other_content_id=other.id, reason="possible_move", state="rejected"
        )
    )
    db.flush()

    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(ContentMatch(content_id=other.id, other_content_id=content.id, reason="possible_move"))
