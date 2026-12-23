"""Files whose bytes cannot be read. That is never the same as a damaged file."""

import os
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import BinaryIO

import pytest
from sqlalchemy import select, update

from runback.activity.service import Actor
from runback.core import clock
from runback.documents import local_copy, pdfs, processing, recognition, service, tools
from runback.documents.models import DocumentInfo, DocumentReading, ImageInfo, TextRecognition
from runback.documents.tools import ToolFailed, ToolStopped, Warnings
from runback.documents.work import CATCH_UP_KIND, CatchUpPayload
from runback.jobs.models import Job
from runback.jobs.service import enqueue, request_cancel, work_by_source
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


def test_files_of_a_source_that_was_switched_off_are_read_once_it_is_on_again(share, run_until_settled):
    entry = share.add("Field notes.pdf", FIELD_NOTES)
    share.source.enabled = False
    share.db.commit()
    run_until_settled()
    failed = service.get_failed_reading(share.db, entry.content_id, "pdf")
    assert failed is not None and failed.error_code == "file_unknown"

    share.source.enabled = True
    _catch_up(share, run_until_settled)

    share.db.expire_all()
    assert share.db.get_one(DocumentInfo, entry.content_id).state == "ok"


def _cancel(share: Share, kind: str) -> None:
    for job_id in share.db.scalars(select(Job.id).where(Job.kind == kind, Job.state == "queued")).all():
        request_cancel(share.db, job_id)

    share.db.commit()


def test_a_reading_cancelled_in_the_queue_is_not_left_waiting(share, run_until_settled):
    entry = share.add("Field notes.pdf", FIELD_NOTES)
    _cancel(share, "documents.read")

    _catch_up(share, run_until_settled)
    _catch_up(share, run_until_settled)

    failed = service.get_failed_reading(share.db, entry.content_id, "pdf")
    assert failed is not None and failed.error_code == "cancelled"
    assert share.db.get(DocumentInfo, entry.content_id) is None


def test_recognition_cancelled_in_the_queue_is_not_left_waiting(
    share, run_jobs, run_until_settled, edge_case_files, monkeypatch
):
    def cancel_the_rest(*_arguments, **_options):
        _cancel(share, "documents.recognise_text")

        raise ToolStopped

    # Page pictures are drawn after recognition was queued and before it starts.
    monkeypatch.setattr(pdfs, "render_page", cancel_the_rest)
    entry = share.add("Scanned map.pdf", edge_case_files("Documents/Scanned map.pdf"))
    run_until_settled()

    _catch_up(share, run_until_settled)

    share.db.expire_all()
    rows = service.get_recognitions(share.db, entry.content_id).values()
    assert [(row.state, row.error_code) for row in rows] == [("failed", "cancelled")] * 2


def _run_first_try(share: Share, run_jobs: Callable[[], int]) -> None:
    """The next try waits for its time."""
    run_jobs()
    assert set(share.db.scalars(select(Job.state).where(Job.error_code == "file_offline"))) == {"queued"}


def test_a_reading_cancelled_between_two_tries_is_not_started_again(share, run_jobs, run_until_settled):
    entry = share.add("Field notes.pdf", FIELD_NOTES)
    share.source.health = "offline"
    share.db.commit()
    _run_first_try(share, run_jobs)
    _cancel(share, "documents.read")

    share.source.health = "healthy"
    _catch_up(share, run_until_settled)
    _catch_up(share, run_until_settled)

    share.db.expire_all()
    failed = service.get_failed_reading(share.db, entry.content_id, "pdf")
    assert failed is not None and failed.error_code == "cancelled"
    assert share.db.get(DocumentInfo, entry.content_id) is None


def test_a_cancelled_second_look_leaves_the_first_result(share, run_jobs, run_until_settled):
    entry = share.add("Field notes.pdf", FIELD_NOTES)
    run_until_settled()
    share.source.health = "offline"
    service.retry_reading(share.db, entry)
    share.db.commit()
    _run_first_try(share, run_jobs)
    _cancel(share, "documents.read")

    share.source.health = "healthy"
    _catch_up(share, run_until_settled)

    share.db.expire_all()
    assert service.get_failed_reading(share.db, entry.content_id, "pdf") is None
    assert share.db.get_one(DocumentInfo, entry.content_id).state == "ok"
    assert share.db.scalars(select(Job.state).where(Job.kind == "documents.read")).all().count("queued") == 0


def test_recognition_cancelled_between_two_tries_is_not_started_again(
    share, run_jobs, run_until_settled, edge_case_files, monkeypatch
):
    draw_page = pdfs.render_page

    def draw_and_disconnect(*arguments, **options):
        share.source.health = "offline"
        share.db.flush()

        return draw_page(*arguments, **options)

    monkeypatch.setattr(pdfs, "render_page", draw_and_disconnect)
    entry = share.add("Scanned map.pdf", edge_case_files("Documents/Scanned map.pdf"))
    _run_first_try(share, run_jobs)
    _cancel(share, "documents.recognise_text")

    monkeypatch.setattr(pdfs, "render_page", draw_page)
    share.source.health = "healthy"
    _catch_up(share, run_until_settled)

    share.db.expire_all()
    rows = service.get_recognitions(share.db, entry.content_id).values()
    assert [(row.state, row.error_code) for row in rows] == [("failed", "cancelled")] * 2


def test_a_reading_that_failed_again_after_a_cancelled_one_is_picked_up(share, run_until_settled):
    entry = share.add("Field notes.pdf", FIELD_NOTES)
    _cancel(share, "documents.read")
    share.source.health = "offline"
    service.retry_reading(share.db, entry)
    share.db.commit()
    run_until_settled()

    share.source.health = "healthy"
    _catch_up(share, run_until_settled)

    share.db.expire_all()
    assert share.db.get_one(DocumentInfo, entry.content_id).state == "ok"


def _cancel_running(share: Share, kind: str) -> None:
    job = share.db.scalars(select(Job).where(Job.kind == kind, Job.state == "running")).first()
    assert job is not None
    request_cancel(share.db, job.id)
    share.db.commit()


def test_a_cancelled_running_reading_says_so(share, run_until_settled, monkeypatch):
    def cancel(context, payload):
        _cancel_running(share, "documents.read")
        context.check_stop()

    monkeypatch.setattr(processing, "_read_pdf", cancel)
    entry = share.add("Field notes.pdf", FIELD_NOTES)

    run_until_settled()

    failed = service.get_failed_reading(share.db, entry.content_id, "pdf")
    assert failed is not None and failed.error_code == "cancelled"


def test_a_cancelled_running_recognition_says_so(share, run_until_settled, edge_case_files, monkeypatch):
    def cancel(context, payload):
        _cancel_running(share, "documents.recognise_text")
        context.check_stop()

    monkeypatch.setattr(processing, "_recognise_page", cancel)
    entry = share.add("Scanned map.pdf", edge_case_files("Documents/Scanned map.pdf"))

    run_until_settled()

    share.db.expire_all()
    rows = service.get_recognitions(share.db, entry.content_id).values()
    assert [(row.state, row.error_code) for row in rows] == [("failed", "cancelled")] * 2


@pytest.fixture
def print_warnings(monkeypatch):
    """Drawing a page for recognition then prints these, and the copies of the file are counted."""

    def start(make_warnings: Callable[[str], Warnings]) -> list[object]:
        run_limited = tools.run_limited
        copy_to_scratch = local_copy.copy_to_scratch
        copies: list[object] = []

        def warn(arguments, **options):
            accept = options.pop("accept_warnings", None)
            output = run_limited(arguments, **options)

            if accept is not None and not accept(make_warnings(arguments[-2])):
                raise ToolFailed("warned")

            return output

        def count_copy(context, handle):
            copies.append(handle)

            return copy_to_scratch(context, handle)

        monkeypatch.setattr(pdfs, "run_limited", warn)
        monkeypatch.setattr(processing, "copy_to_scratch", count_copy)

        return copies

    return start


def _odd_font(path: str) -> Warnings:
    return Warnings((f"Syntax Warning ({len(path)}): odd font",), is_complete=True)


def test_a_warning_the_whole_file_gives_too_does_not_copy_it_for_every_page(
    share, run_until_settled, edge_case_files, monkeypatch, print_warnings
):
    monkeypatch.setattr(recognition, "recognise_text", lambda path, *, workdir: "silver key")
    copies = print_warnings(_odd_font)
    entry = share.add("Scanned map.pdf", edge_case_files("Documents/Scanned map.pdf"))

    run_until_settled()

    # One copy to read the file, one to check the warning of the first page that is recognised.
    assert len(copies) == 2
    info = share.db.get_one(DocumentInfo, entry.content_id)
    assert info.reader_warnings == ["Syntax Warning (#): odd font"]


def test_a_page_without_text_is_only_believed_from_a_complete_copy(
    share, run_until_settled, edge_case_files, print_warnings
):
    copies = print_warnings(_odd_font)
    entry = share.add("Scanned map.pdf", edge_case_files("Documents/Scanned map.pdf"))

    run_until_settled()

    # The second page too, although its warning is known by then.
    assert len(copies) == 3
    rows = service.get_recognitions(share.db, entry.content_id).values()
    assert [row.state for row in rows] == ["nothing", "nothing"]


def test_a_picture_with_more_warnings_than_were_read_is_drawn_from_a_copy(
    share, run_until_settled, edge_case_files, monkeypatch, print_warnings
):
    monkeypatch.setattr(recognition, "recognise_text", lambda path, *, workdir: "silver key")
    copies = print_warnings(lambda _path: Warnings(("Syntax Warning: odd font",), is_complete=False))
    share.add("Scanned map.pdf", edge_case_files("Documents/Scanned map.pdf"))

    run_until_settled()

    assert len(copies) == 3


def _warnings_of(script: str, workdir: Path) -> Warnings:
    seen: list[Warnings] = []

    def accept(warnings: Warnings) -> bool:
        seen.append(warnings)

        return True

    tools.run_limited(["sh", "-c", script], workdir=workdir, timeout_seconds=10, accept_warnings=accept)

    return seen[0]


def test_a_new_warning_after_many_known_ones_is_seen(tmp_path):
    script = "yes 'odd font' | head -n 1000 >&2; echo 'read error' >&2"

    warnings = _warnings_of(script, tmp_path)

    assert warnings.is_complete
    assert (len(warnings.lines), warnings.lines[-1]) == (1001, "read error")


def test_half_a_warning_is_not_a_warning_of_its_own(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "WARNING_LIMIT_BYTES", 5000)

    warnings = _warnings_of("yes 'odd font' | head -n 1000 >&2", tmp_path)

    assert not warnings.is_complete
    assert set(warnings.lines) == {"odd font"}
