"""Files whose bytes cannot be read. That is never the same as a damaged file."""

import os
from collections.abc import Callable
from datetime import timedelta
from typing import BinaryIO

import pytest
from sqlalchemy import select, update

from runback.activity.service import Actor
from runback.core import clock
from runback.documents import pdfs, recognition, service
from runback.documents.models import DocumentInfo, DocumentReading, ImageInfo, TextRecognition
from runback.documents.tools import ToolStopped
from runback.documents.work import CATCH_UP_KIND, CatchUpPayload
from runback.jobs.models import Job
from runback.jobs.service import enqueue, work_by_source
from runback.sources.local import LocalFileSource

from .conftest import FIELD_NOTES, Share


class DroppedConnection:
    """An open file whose source goes away after the first bytes."""

    def __init__(self, file: BinaryIO) -> None:
        self._file = file
        self._reads = 0

    def __enter__(self):
        return self

    def __exit__(self, *_error):
        self._file.close()

    def close(self):
        self._file.close()

    def read(self, size):
        self._reads += 1

        if self._reads > 1:
            raise OSError(5, "Input/output error")

        return self._file.read(min(size, 100))


@pytest.fixture(autouse=True)
def no_recognition(monkeypatch):
    monkeypatch.setattr(recognition, "recognise_text", lambda path, *, workdir: "")


@pytest.fixture
def drop_connections(monkeypatch):
    open_file = LocalFileSource.open
    monkeypatch.setattr(LocalFileSource, "open", lambda self, path: DroppedConnection(open_file(self, path)))


@pytest.fixture
def run_until_settled(share, run_jobs):
    """Runs the jobs, also those that wait for their next try."""

    def run():
        while run_jobs():
            share.db.execute(update(Job).where(Job.state == "queued").values(run_after=None))
            share.db.commit()

    return run


def _catch_up(share: Share, run_until_settled: Callable[[], None]) -> None:
    """What the worker does by itself every few minutes, for work that failed a while ago."""
    earlier = clock.now() - timedelta(minutes=6)
    share.db.execute(update(DocumentReading).values(updated_at=earlier))
    share.db.execute(update(TextRecognition).values(updated_at=earlier))
    enqueue(share.db, CATCH_UP_KIND, CatchUpPayload(), dedupe_key="all", requested_by=Actor("app"))
    share.db.commit()
    run_until_settled()


@pytest.mark.parametrize(
    ("name", "source_name", "table"),
    [
        ("notes.pdf", "Documents/Scanned map.pdf", DocumentInfo),
        ("photo.jpg", "Images/Rotated photo.jpg", ImageInfo),
    ],
)
def test_a_connection_that_drops_while_reading_is_not_damage(
    share, run_until_settled, edge_case_files, drop_connections, name, source_name, table
):
    entry = share.add(name, edge_case_files(source_name))

    run_until_settled()

    assert share.db.get(table, entry.content_id) is None
    job = share.db.scalars(select(Job)).one()
    assert (job.state, job.attempts, job.error_code) == ("failed", 3, "file_unreadable")


def test_a_failed_second_look_keeps_the_text_that_was_read(share, run_until_settled, monkeypatch):
    entry = share.add("Field notes.pdf", FIELD_NOTES)
    run_until_settled()

    def stop(*_arguments):
        raise pdfs.UnreadablePdf("unparsed", "stopped", "Stopped.")

    monkeypatch.setattr(pdfs, "read_facts", stop)
    service.retry_reading(share.db, entry)
    share.db.commit()
    run_until_settled()

    share.db.expire_all()
    assert share.db.get_one(DocumentInfo, entry.content_id).page_count == 2
    assert service.count_text_pages(share.db, entry.content_id) == 2


def test_a_pdf_reader_that_was_killed_leaves_the_pdf_unparsed(share, run_until_settled, monkeypatch):
    def stop(*_arguments, **_options):
        raise ToolStopped

    monkeypatch.setattr(pdfs, "run_limited", stop)
    entry = share.add("Field notes.pdf", FIELD_NOTES)
    run_until_settled()

    info = share.db.get_one(DocumentInfo, entry.content_id)
    assert (info.state, info.error_code) == ("unparsed", "stopped")


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read every file")
def test_a_file_without_permission_is_denied_until_it_opens(share, signed_in_client, run_until_settled):
    entry = share.add("Field notes.pdf", FIELD_NOTES)
    path = share.root / "Field notes.pdf"
    path.chmod(0)

    run_until_settled()

    details = signed_in_client.get(f"/api/documents/files/{entry.id}").json()
    assert (details["availability"], details["state"]) == ("denied", "unreadable")
    assert details["error_code"] == "file_denied"
    assert [item.error_code for item in service.list_unreadable(share.db)] == ["file_denied"]

    path.chmod(0o644)
    _catch_up(share, run_until_settled)

    details = signed_in_client.get(f"/api/documents/files/{entry.id}").json()
    assert (details["availability"], details["state"]) == ("available", "ok")
    assert service.list_unreadable(share.db) == []


def test_an_offline_file_is_read_once_its_source_is_back(share, signed_in_client, run_until_settled):
    entry = share.add("Field notes.pdf", FIELD_NOTES)
    share.source.health = "offline"
    share.db.commit()
    run_until_settled()
    url = f"/api/documents/files/{entry.id}"

    assert signed_in_client.get(url).json()["error_code"] == "file_offline"

    # Still away: no new job that is bound to fail.
    _catch_up(share, run_until_settled)
    assert share.db.scalars(select(Job.kind)).all().count("documents.read") == 1

    share.source.health = "healthy"
    _catch_up(share, run_until_settled)
    assert signed_in_client.get(url).json()["state"] == "ok"


def test_trying_again_with_success_settles_the_earlier_failure(share, run_until_settled):
    entry = share.add("Field notes.pdf", FIELD_NOTES)
    share.source.health = "offline"
    share.db.commit()
    run_until_settled()
    assert [work.failed for work in work_by_source(share.db)[share.source.id]] == [1]

    share.source.health = "healthy"
    service.retry_reading(share.db, entry)
    share.db.commit()
    run_until_settled()

    assert work_by_source(share.db) == {}


def test_recognition_says_why_it_failed_and_continues_when_the_source_is_back(
    share, run_until_settled, edge_case_files, monkeypatch
):
    draw_page = pdfs.render_page

    def draw_and_disconnect(*arguments, **options):
        share.source.health = "offline"
        share.db.flush()

        return draw_page(*arguments, **options)

    # The source goes away while the page pictures are drawn, so before recognition starts.
    monkeypatch.setattr(pdfs, "render_page", draw_and_disconnect)
    entry = share.add("Scanned map.pdf", edge_case_files("Documents/Scanned map.pdf"))
    run_until_settled()

    states = service.get_recognitions(share.db, entry.content_id).values()
    assert {(row.state, row.error_code) for row in states} == {("failed", "file_offline")}

    monkeypatch.setattr(pdfs, "render_page", draw_page)
    monkeypatch.setattr(recognition, "recognise_text", lambda path, *, workdir: "silver key")
    share.source.health = "healthy"
    _catch_up(share, run_until_settled)

    share.db.expire_all()
    states = service.get_recognitions(share.db, entry.content_id).values()
    assert [row.state for row in states] == ["found", "found"]


def test_work_of_a_killed_worker_does_not_wait_for_ever(share, run_until_settled):
    entry = share.add("Field notes.pdf", FIELD_NOTES, announce=False)
    long_ago = clock.now() - timedelta(hours=1)
    share.db.add(
        DocumentReading(content_id=entry.content_id, kind="pdf", state="running", updated_at=long_ago)
    )
    share.db.flush()
    enqueue(share.db, CATCH_UP_KIND, CatchUpPayload(), dedupe_key="all", requested_by=Actor("app"))
    share.db.commit()

    run_until_settled()

    share.db.expire_all()
    failed = service.get_failed_reading(share.db, entry.content_id, "pdf")
    assert failed is not None and failed.error_code == "interrupted"
