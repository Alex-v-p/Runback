import shutil
from datetime import datetime

import pytest
from sqlalchemy import func, select

from runback.core.config import get_settings
from runback.demo.edge_cases_documents import IMAGE_TEXT, SCANNED_PAGE_TEXT
from runback.documents import processing, recognition, service
from runback.documents.models import DocumentInfo, DocumentPage, ImageInfo, TextSource
from runback.documents.tools import ToolMissing
from runback.jobs.models import Job
from runback.sources.models import Content, Entry

from .conftest import FIELD_NOTES, Share

PHRASE = "copper lantern at the east lookout"


def _texts(share: Share, entry: Entry, number: int) -> dict[TextSource, str]:
    assert entry.content_id is not None

    return service.get_page_texts(share.db, entry.content_id, number)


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
    assert "Building the lookout" in _texts(share, entry, 1)["embedded"]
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

    assert _texts(share, entry, 1) == {"ocr": "silver key"}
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

    assert expected in _texts(share, entry, 1)["ocr"].upper()


def test_files_with_the_same_bytes_and_different_kinds_are_both_read(share, run_jobs, edge_case_files):
    picture = share.add("Not a picture.png", edge_case_files("Images/Not a picture.png"))
    document = share.add("Web page.pdf", edge_case_files("Documents/Web page.pdf"))
    assert picture.content_id == document.content_id

    run_jobs()

    assert share.db.get_one(ImageInfo, picture.content_id).error_code == "not_an_image"
    assert share.db.get_one(DocumentInfo, document.content_id).error_code == "not_a_pdf"


def test_a_later_embedded_text_leaves_the_recognised_text_alone(
    share, run_jobs, signed_in_client, no_recognition
):
    entry = share.add("Field notes.pdf", FIELD_NOTES)
    share.db.add(DocumentPage(content_id=entry.content_id, page_number=2, text="seen", text_source="ocr"))
    share.db.commit()

    run_jobs()

    texts = _texts(share, entry, 2)
    assert PHRASE in texts["embedded"] and texts["ocr"] == "seen"
    page = signed_in_client.get(f"/api/documents/files/{entry.id}/pages/2").json()
    assert (page["text_source"], page["recognised_text"]) == ("embedded", "seen")
    details = signed_in_client.get(f"/api/documents/files/{entry.id}").json()
    assert details["pdf"]["pages_with_text"] == 2


def test_pages_beyond_the_limit_are_reported_as_not_read(
    share, run_jobs, signed_in_client, edge_case_files, monkeypatch, no_recognition
):
    monkeypatch.setattr(processing, "MAX_RENDERED_PAGES", 1)
    entry = share.add("Scanned map.pdf", edge_case_files("Documents/Scanned map.pdf"))

    run_jobs()

    url = f"/api/documents/files/{entry.id}"
    assert signed_in_client.get(url).json()["pdf"]["pages_not_read"] == 1
    assert signed_in_client.get(f"{url}/pages/1").json()["recognition_state"] == "nothing"
    assert signed_in_client.get(f"{url}/pages/2").json()["recognition_state"] == "not_read"


def test_failed_recognition_is_counted(share, run_jobs, signed_in_client, edge_case_files, monkeypatch):
    def fail(path, *, workdir):
        raise ToolMissing("tesseract")

    monkeypatch.setattr(recognition, "recognise_text", fail)
    entry = share.add("Scanned map.pdf", edge_case_files("Documents/Scanned map.pdf"))

    run_jobs()

    pdf = signed_in_client.get(f"/api/documents/files/{entry.id}").json()["pdf"]
    assert (pdf["pages_waiting_for_text"], pdf["pages_failed_text"]) == (0, 2)
