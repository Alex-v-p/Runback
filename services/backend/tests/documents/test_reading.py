import os
import shutil
from datetime import datetime

import pytest
from sqlalchemy import func, select

from runback.core.config import get_settings
from runback.demo.edge_cases_documents import IMAGE_TEXT, SCANNED_PAGE_TEXT
from runback.documents import recognition, service
from runback.documents.models import DocumentInfo, DocumentPage, ImageInfo
from runback.jobs.models import Job
from runback.sources.models import Content, Entry

from .conftest import FIELD_NOTES, Share

PHRASE = "copper lantern at the east lookout"


def _page(share: Share, entry: Entry, number: int) -> DocumentPage:
    assert entry.content_id is not None
    page = service.get_page(share.db, entry.content_id, number)
    assert page is not None

    return page


@pytest.fixture
def no_recognition(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(recognition, "recognise_text", lambda path, *, workdir: "")


def test_field_notes_text_is_stored_per_page(share, run_jobs, no_recognition):
    entry = share.add("Field notes.pdf", FIELD_NOTES)

    run_jobs()

    info = share.db.get_one(DocumentInfo, entry.content_id)
    assert (info.state, info.page_count, info.title) == ("ok", 2, "Signal Ridge | Field notes")
    pages_with_phrase = share.db.scalars(
        select(DocumentPage.page_number).where(DocumentPage.text.contains(PHRASE))
    ).all()
    assert pages_with_phrase == [2]
    assert "Building the lookout" in _page(share, entry, 1).text
    thumbnail = service.find_thumbnail(share.db, entry.content_id)
    assert thumbnail is not None and thumbnail.is_relative_to(get_settings().derived_dir)
    assert service.find_page_picture(share.db, entry.content_id, 2) is not None


def test_reading_leaves_the_original_untouched_and_is_not_repeated(share, run_jobs, no_recognition):
    entry = share.add("Field notes.pdf", FIELD_NOTES)
    path = share.root / "Field notes.pdf"
    before = (path.read_bytes(), path.stat().st_mtime_ns)

    run_jobs()
    service.on_content_ready(share.db, share.db.get_one(Content, entry.content_id), entry)

    assert (path.read_bytes(), path.stat().st_mtime_ns) == before
    assert [item.name for item in share.root.iterdir()] == ["Field notes.pdf"]
    assert run_jobs() == 0


@pytest.mark.parametrize(
    ("name", "state", "code"),
    [
        ("Documents/Locked diary.pdf", "locked", "locked"),
        ("Documents/Damaged journal.pdf", "damaged", "damaged"),
        ("Documents/Empty journal.pdf", "damaged", "empty"),
        ("Documents/Web page.pdf", "damaged", "not_a_pdf"),
    ],
)
def test_an_unreadable_pdf_has_its_own_state_and_no_text(share, run_jobs, edge_case_files, name, state, code):
    entry = share.add("file.pdf", edge_case_files(name))

    run_jobs()

    info = share.db.get_one(DocumentInfo, entry.content_id)
    assert (info.state, info.error_code) == (state, code)
    assert share.db.scalar(select(func.count()).select_from(DocumentPage)) == 0
    assert [item.state for item in service.list_unreadable(share.db)] == [state]


@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("Images/Corrupt picture.jpg", "damaged"),
        ("Images/Empty picture.png", "empty"),
        ("Images/Not a picture.png", "not_an_image"),
    ],
)
def test_a_broken_image_is_reported(share, run_jobs, edge_case_files, name, code):
    entry = share.add("picture.png", edge_case_files(name))

    run_jobs()

    info = share.db.get_one(ImageInfo, entry.content_id)
    assert (info.state, info.error_code) == ("failed", code)
    assert share.db.scalar(select(func.count()).select_from(Job).where(Job.state != "succeeded")) == 0


def test_a_rotated_image_is_measured_as_shown(share, run_jobs, edge_case_files, no_recognition):
    entry = share.add("photo.jpg", edge_case_files("Images/Rotated photo.jpg"))

    run_jobs()

    info = share.db.get_one(ImageInfo, entry.content_id)
    assert (info.width, info.height, info.orientation) == (180, 320, 6)
    assert info.taken_local == datetime(2025, 3, 14, 21, 5, 9)
    assert info.taken_utc_offset_minutes is None


def test_recognised_text_is_stored_apart_and_nothing_found_is_not_a_failure(
    share, run_jobs, edge_case_files, monkeypatch
):
    answers = iter(["silver key", ""])
    monkeypatch.setattr(recognition, "recognise_text", lambda path, *, workdir: next(answers))
    entry = share.add("Scanned map.pdf", edge_case_files("Documents/Scanned map.pdf"))

    run_jobs()

    page = _page(share, entry, 1)
    assert (page.text, page.text_source) == ("silver key", "ocr")
    states = {
        number: row.state for number, row in service.get_recognitions(share.db, entry.content_id).items()
    }
    assert states == {1: "found", 2: "nothing"}


def test_embedded_text_is_not_sent_to_recognition(share, run_jobs):
    entry = share.add("Field notes.pdf", FIELD_NOTES)

    run_jobs()

    assert service.get_recognitions(share.db, entry.content_id) == {}


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="Tesseract is not in this image")
@pytest.mark.parametrize(
    ("name", "kind", "expected"),
    [
        ("Images/Printed note.png", "png", IMAGE_TEXT),
        ("Documents/Scanned map.pdf", "pdf", SCANNED_PAGE_TEXT),
    ],
)
def test_tesseract_reads_printed_text(share, run_jobs, edge_case_files, name, kind, expected):
    entry = share.add(f"printed.{kind}", edge_case_files(name))

    run_jobs()

    assert expected in _page(share, entry, 1).text.upper()


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read every file")
def test_a_file_without_permission_is_denied_and_not_damaged(share, run_jobs):
    entry = share.add("Field notes.pdf", FIELD_NOTES)
    (share.root / "Field notes.pdf").chmod(0)

    run_jobs()

    job = share.db.scalars(select(Job)).one()
    assert (job.state, job.error_code) == ("failed", "file_denied")
    assert share.db.get(DocumentInfo, entry.content_id) is None
