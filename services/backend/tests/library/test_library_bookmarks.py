"""What the database accepts as a bookmark: a moment, a whole file or one page of a PDF."""

from collections.abc import Callable
from uuid import UUID

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from runback.core import clock
from runback.games.models import Recording
from runback.library.models import Bookmark
from runback.moments.models import Moment
from runback.sources.models import Content, Dataset, Entry, Source


@pytest.fixture
def targets(db: Session) -> dict[str, UUID]:
    """The ids of one of each thing that a bookmark can point to."""
    source = Source(key="Recordings", display_name="Recordings", root_path="Recordings", origin="demo")
    content = Content(media_kind="pdf", size_bytes=1, fingerprint="f", fingerprint_kind="full")
    recording = Recording(origin="suggested")
    db.add_all([source, content, recording])
    db.flush()

    dataset = Dataset(source_id=source.id, relative_path="", display_name="Recordings")
    moment = Moment(recording_id=recording.id, content_id=content.id, start_ms=1000, origin="owner")
    db.add_all([dataset, moment])
    db.flush()

    entry = Entry(
        source_id=source.id,
        dataset_id=dataset.id,
        kind="file",
        name="map.pdf",
        relative_path="map.pdf",
        name_key="mappdf",
        sort_key="map.pdf",
        depth=1,
        content_id=content.id,
        last_seen_generation=1,
    )
    db.add(entry)
    db.flush()

    return {"moment_id": moment.id, "entry_id": entry.id, "content_id": content.id}


@pytest.fixture
def add_bookmark(db: Session, targets: dict[str, UUID]) -> Callable[..., Bookmark]:
    """Adds a bookmark with the named targets, or raises `IntegrityError` and changes nothing."""

    def add(*names: str, page_number: int | None = None) -> Bookmark:
        bookmark = Bookmark(page_number=page_number, **{name: targets[name] for name in names})

        with db.begin_nested():
            db.add(bookmark)

        return bookmark

    return add


def test_a_moment_a_file_and_its_pages_can_each_be_bookmarked(add_bookmark):
    add_bookmark("moment_id")
    add_bookmark("entry_id")
    add_bookmark("entry_id", "content_id", page_number=1)
    add_bookmark("entry_id", "content_id", page_number=2)


@pytest.mark.parametrize(
    ("names", "page_number"),
    [
        ((), None),
        (("content_id",), None),
        (("moment_id", "entry_id"), None),
        (("entry_id",), 1),
        (("moment_id", "content_id"), 1),
        (("entry_id", "content_id"), 0),
    ],
    ids=["nothing", "only bytes", "two targets", "page without version", "page of a moment", "page 0"],
)
def test_other_targets_are_refused(add_bookmark, names: tuple[str, ...], page_number: int | None):
    with pytest.raises(IntegrityError):
        add_bookmark(*names, page_number=page_number)


@pytest.mark.parametrize(
    ("names", "page_number"),
    [(("moment_id",), None), (("entry_id",), None), (("entry_id", "content_id"), 3)],
    ids=["moment", "file", "page"],
)
def test_a_target_has_one_live_bookmark(
    db: Session, add_bookmark, names: tuple[str, ...], page_number: int | None
):
    first = add_bookmark(*names, page_number=page_number)

    with pytest.raises(IntegrityError):
        add_bookmark(*names, page_number=page_number)

    first.deleted_at = clock.now()
    db.flush()

    add_bookmark(*names, page_number=page_number)
