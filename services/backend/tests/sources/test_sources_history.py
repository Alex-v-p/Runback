"""What scans leave in the history."""

import pytest
from sqlalchemy import select

from runback.jobs.models import Job
from runback.jobs.service import request_cancel
from runback.sources.models import Entry
from runback.sources.observe import observe_dataset
from runback.sources.registration import add_source
from runback.sources.scan_requests import ScanRequest, request_scan
from tests.sources.conftest import AN_HOUR, RECORDINGS, RUN_A, Library

YEAR = f"{RECORDINGS}/2024"


def test_a_year_that_returns_answers_its_absence(library: Library):
    library.move(YEAR, "elsewhere")
    library.scan()
    [gone] = library.events("dataset.unavailable")
    assert (gone.outcome, gone.actor_type) == ("pending", "app")
    assert gone.context and gone.context["year"]["name"] == "2024"

    library.move("elsewhere", YEAR)
    library.scan()

    [back] = library.events("dataset.available")
    assert (back.outcome, back.answers_event_id) == ("succeeded", gone.id)
    # Nothing is written into the first one.
    assert library.events("dataset.unavailable") == [gone]


def test_the_answer_about_a_year_names_the_question(library: Library):
    for file in library.path(YEAR).rglob("*"):
        if file.is_file():
            file.unlink()

    library.scan()
    [question] = library.events("scan.needs_confirmation")
    library.confirm(YEAR)

    [answer] = library.events("scan.confirmed")
    assert answer.answers_event_id == question.id
    assert answer.facts and answer.facts["gone"] == answer.facts["known_files"]


def test_a_new_file_keeps_which_check_found_it(library: Library):
    library.write(f"{RUN_A}/New.mp4", b"new", age=AN_HOUR)
    library.scan()

    event = library.events("scan.finished")[-1]
    entry = library.entry(f"{RUN_A}/New.mp4")
    assert entry.first_seen_event_id == event.id
    found = library.db.scalars(select(Entry.name).where(Entry.first_seen_event_id == event.id))
    assert "New.mp4" in set(found)
    assert event.facts and {"name": "2024", "added": 1}.items() <= event.facts["years"][-1].items()


def test_a_stopped_check_is_written_down_and_asking_for_one_is_not(
    library: Library, monkeypatch: pytest.MonkeyPatch
):
    job = request_scan(library.db, ScanRequest(), by_owner=True)
    library.db.commit()

    def stop_meanwhile(*args, **values):
        request_cancel(library.db, job.id)
        library.db.commit()
        return observe_dataset(*args, **values)

    monkeypatch.setattr("runback.sources.scan.observe_dataset", stop_meanwhile)
    before = library.count_events()
    library._run_jobs()
    library.db.expire_all()

    assert library.db.get_one(Job, job.id).state == "cancelled"
    [stopped] = library.events("scan.stopped")
    assert (stopped.outcome, stopped.actor_type) == ("cancelled", "owner")
    assert library.count_events() == before + 1


def test_two_sources_with_one_name_get_different_keys(library: Library):
    for name in ("One", "Two"):
        library.write(f"{name}/a.mp4", b"x")

    keys = [add_source(library.db, name, "My Archive").key for name in ("One", "Two")]

    assert keys == ["my-archive", "my-archive-2"]
    assert library.source(RECORDINGS).key == "recordings"
