"""The sources page: adding and removing folders, scans, questions, work and hiding."""

from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from runback import features
from runback.activity.models import ActivityEvent
from runback.activity.service import APP
from runback.api.app import create_app
from runback.core import clock
from runback.core.config import get_settings
from runback.core.db import session_scope
from runback.demo.service import build_demo_library
from runback.jobs.models import Job
from runback.jobs.periodic import enqueue_periodic_jobs
from runback.jobs.service import enqueue, find_jobs
from runback.sources.jobs import REACHABILITY_KIND, ReachabilityRequest
from runback.sources.models import Source
from runback.sources.registration import register_demo_sources
from runback.sources.scan_requests import SCAN_KIND, ScanRequest, request_scan
from tests.demo.volume import new_demo_volume
from tests.sources.conftest import (
    ARCHIVE,
    LOOKOUT,
    MOBILE,
    RECORDINGS,
    RECOVERED,
    RUN_A,
    SESSION_2,
    SESSION_10,
    Library,
)


@pytest.fixture
def api(library: Library, signed_in_client: TestClient) -> TestClient:
    return signed_in_client


def sources(api: TestClient) -> dict[str, dict]:
    return {source["root_path"]: source for source in api.get("/api/sources").json()["items"]}


def test_the_list_shows_counts_and_health_per_year(api: TestClient):
    listed = sources(api)

    assert {name: (source["files"], source["health"]) for name, source in listed.items()} == {
        RECORDINGS: (8, "healthy"),
        ARCHIVE: (3, "healthy"),
    }
    assert sum(source["folders"] for source in listed.values()) == 90
    years = {year["relative_path"]: year for year in listed[RECORDINGS]["datasets"]}
    assert (years["2024"]["files"], years["2024"]["year"], years["2026"]["files"]) == (4, 2024, 0)
    assert years["2024"]["last_scan"]["state"] == "complete"
    assert years["2024"]["question"] is None


# ---------------------------------------------------------------- adding and removing


def test_removing_and_adding_a_source_keeps_its_files_and_marks(api: TestClient, library: Library):
    bookmark = library.bookmark(f"{ARCHIVE}/{RECOVERED}")
    ids = {bookmark.entry_id}
    source_id = sources(api)[ARCHIVE]["id"]

    assert api.post(f"/api/sources/{source_id}/remove").json()["removed_at"] is not None
    assert ARCHIVE not in sources(api)

    # Neither a restart of the demo nor a scan brings it back.
    assert register_demo_sources(library.db, get_settings()) == []
    library.scan()
    assert library.source(ARCHIVE).removed_at is not None

    folders = {item["root_path"]: item for item in api.get("/api/sources/available").json()["items"]}
    assert folders[ARCHIVE]["was_removed"] is True

    added = api.post("/api/sources", json={"root_path": ARCHIVE})
    library.work()

    assert (added.status_code, added.json()["id"]) == (201, source_id)
    assert {library.entry_id(f"{ARCHIVE}/{RECOVERED}")} == ids
    assert library.count() == 11


def test_a_removed_source_does_not_take_part_in_moves(api: TestClient, library: Library):
    entry_id = library.entry_id(f"{ARCHIVE}/{RECOVERED}")
    api.post(f"/api/sources/{sources(api)[ARCHIVE]['id']}/remove")
    library.move(f"{ARCHIVE}/{RECOVERED}", f"Recordings/2025/{RECOVERED}")

    library.scan()

    assert library.entry_id(f"Recordings/2025/{RECOVERED}") != entry_id
    assert library.entry_id(f"{ARCHIVE}/{RECOVERED}") == entry_id


@pytest.mark.parametrize("root_path", ["Recordings/2024", "", "Other name"])
def test_a_folder_that_shares_files_with_a_source_is_refused(
    api: TestClient, library: Library, root_path: str
):
    if root_path == "Other name":
        # The same year under another name, as when one folder is mounted twice.
        library.move("Recordings/2024/Terraria", "Other name")
        library.path("Recordings/2024/Terraria").mkdir()
        library.move("Other name", "Recordings/Terraria")
        root_path = "Recordings/Terraria"

    response = api.post("/api/sources", json={"root_path": root_path})

    assert (response.status_code, response.json()["code"]) == (409, "source_overlap")


@pytest.mark.parametrize("root_path", ["../outside", "Nowhere", "/etc"])
def test_only_visible_folders_can_be_added(api: TestClient, root_path: str):
    response = api.post("/api/sources", json={"root_path": root_path})

    assert (response.status_code, response.json()["code"]) == (400, "folder_not_visible")


def test_a_new_folder_is_scanned_after_adding_it(api: TestClient, library: Library):
    library.write("Extra/2022/Portal/run.mp4", b"synthetic")

    added = api.post("/api/sources", json={"root_path": "Extra", "display_name": " More "}).json()
    assert (added["display_name"], added["origin"], added["scan"]["state"]) == (
        "More",
        "configured",
        "queued",
    )

    library.work()
    assert library.entry("Extra/2022/Portal/run.mp4").content_id is not None
    assert library.dataset("Extra/2022").year == 2022


def test_a_source_can_be_renamed(api: TestClient):
    source_id = sources(api)[ARCHIVE]["id"]

    renamed = api.patch(f"/api/sources/{source_id}", json={"display_name": "Old years"})

    assert renamed.json()["display_name"] == "Old years"
    assert api.patch(f"/api/sources/{source_id}", json={"display_name": "  "}).status_code == 422


# ---------------------------------------------------------------- scans and questions


def test_asking_twice_for_a_scan_joins_the_first(api: TestClient, library: Library):
    first = api.post("/api/sources/scan", json={}).json()
    second = api.post("/api/sources/scan", json={}).json()

    assert first["id"] == second["id"]
    # The check itself gets a line when it finds something.
    assert library.events("scan.requested") == []


def test_refreshing_a_folder_scans_the_year_it_is_in(api: TestClient, library: Library):
    library.write(f"{RUN_A}/New.mp4", b"new")
    folder_id = library.entry_id(RUN_A)

    assert api.post("/api/sources/scan", json={"entry_id": str(folder_id)}).status_code == 202

    assert library.work()["files"] == 5
    assert library.entry(f"{RUN_A}/New.mp4").parent_id == folder_id


def test_a_scan_of_something_unknown_is_refused(api: TestClient):
    assert api.post("/api/sources/scan", json={"source_id": str(uuid4())}).status_code == 404
    assert api.post("/api/sources/scan", json={"entry_id": str(uuid4())}).status_code == 404
    two = {"source_id": str(uuid4()), "dataset_id": str(uuid4())}
    assert api.post("/api/sources/scan", json=two).status_code == 400


def test_the_owner_answers_a_question(api: TestClient, library: Library):
    for path in (SESSION_2, SESSION_10, MOBILE):
        library.delete(path)

    library.scan()
    [question] = [year["question"] for year in sources(api)[RECORDINGS]["datasets"] if year["question"]]
    assert (question["gone"], question["known_files"], question["reason"]) == (3, 4, "most_files_gone")
    assert "2024/Terraria/Run A/Session 2.mp4" in question["examples"]

    response = api.post(f"/api/sources/scans/{question['scan_run_id']}/confirm")
    assert response.status_code == 202
    library.work()

    years = {year["relative_path"]: year for year in sources(api)[RECORDINGS]["datasets"]}
    assert (years["2024"]["question"], years["2024"]["missing_files"]) == (None, 3)
    assert api.post(f"/api/sources/scans/{question['scan_run_id']}/confirm").status_code == 409


def test_scans_and_their_errors_are_listed_in_pages(api: TestClient, library: Library):
    library.path(SESSION_2).chmod(0)
    library.set_age(SESSION_2, 9000)
    library.scan(RECORDINGS)
    source_id = sources(api)[RECORDINGS]["id"]

    first = api.get(f"/api/sources/{source_id}/scans", params={"limit": 3}).json()
    rest = api.get(f"/api/sources/{source_id}/scans", params={"cursor": first["next_cursor"]}).json()
    runs = [*first["items"], *rest["items"]]
    assert len({run["id"] for run in runs}) == len(runs) == 8

    [failed] = [run for run in runs if run["error_count"]]
    errors = api.get(f"/api/sources/scans/{failed['id']}/errors").json()["items"]
    assert [(error["relative_path"], error["code"]) for error in errors] == [
        ("2024/Terraria/Run A/Session 2.mp4", "denied")
    ]


def test_a_cursor_of_another_list_is_refused(api: TestClient):
    source_id = sources(api)[RECORDINGS]["id"]
    cursor = api.get(f"/api/sources/{source_id}/scans", params={"limit": 1}).json()["next_cursor"]

    response = api.get("/api/sources/matches", params={"cursor": cursor})

    assert (response.status_code, response.json()["code"]) == (400, "invalid_cursor")


def test_the_scan_interval_can_be_changed_and_switched_off(api: TestClient, library: Library):
    [scan] = [job for job in features.PERIODIC_JOBS if job.kind == "sources.scan"]
    assert scan.interval(library.db) == timedelta(hours=1)

    settings = {"rescan_minutes": 5, "stable_after_seconds": 30}
    assert api.put("/api/sources/settings", json=settings).json() == settings
    assert scan.interval(library.db) == timedelta(minutes=5)

    api.put("/api/sources/settings", json={**settings, "rescan_minutes": None})
    assert scan.interval(library.db) is None
    assert api.put("/api/sources/settings", json={"rescan_minutes": 0}).status_code == 422


def waiting_scans(library: Library) -> list[str]:
    jobs = library.db.scalars(select(Job).where(Job.kind == SCAN_KIND, Job.state == "queued"))

    return [job.requested_by for job in jobs]


def test_a_new_library_gets_no_regular_scan_next_to_its_first(shares: Library):
    request_scan(shares.db, ScanRequest(), trigger="added")

    enqueue_periodic_jobs()

    assert waiting_scans(shares) == ["app:added"]


def test_regular_scans_start_one_interval_after_the_first_source(library: Library):
    enqueue_periodic_jobs()
    assert waiting_scans(library) == []

    library.source(RECORDINGS).created_at = clock.now() - timedelta(hours=1)
    library.db.flush()

    enqueue_periodic_jobs()
    assert waiting_scans(library) == ["app"]


def test_without_sources_there_is_no_regular_scan(library: Library):
    for name in (RECORDINGS, ARCHIVE):
        source = library.source(name)
        source.created_at = clock.now() - timedelta(days=1)
        source.removed_at = clock.now()

    library.db.flush()
    enqueue_periodic_jobs()

    assert waiting_scans(library) == []


def test_a_scan_says_why_it_was_started(shares: Library):
    request_scan(shares.db, ScanRequest(), trigger="added")
    shares.work()
    assert shares.run(RECORDINGS).trigger == "added"

    request_scan(shares.db, ScanRequest(), by_owner=True)
    shares.work()
    assert shares.run(RECORDINGS).trigger == "owner"


def fail_waiting_scan(library: Library) -> None:
    job = library.db.scalars(select(Job).where(Job.kind == SCAN_KIND, Job.state == "queued")).one()
    job.state = "failed"
    job.error_code = "unexpected_error"
    job.finished_at = clock.now()
    library.db.flush()


def test_a_scan_of_everything_settles_the_failed_scan_of_a_source(api: TestClient, library: Library):
    source_id = library.source(RECORDINGS).id
    url = f"/api/sources/{source_id}/work"
    request_scan(library.db, ScanRequest(source_ids=[source_id]), trigger="added")
    fail_waiting_scan(library)
    assert [(work["kind"], work["failed"]) for work in api.get(url).json()] == [(SCAN_KIND, 1)]

    # The regular scan, as the job queue starts it.
    request_scan(library.db, ScanRequest())
    library.work()

    assert api.get(url).json() == []
    assert api.post(f"{url}/retry", json={}).json() == {"queued": 0}

    # A newer failure counts again.
    request_scan(library.db, ScanRequest(source_ids=[source_id]))
    fail_waiting_scan(library)
    assert [work["failed"] for work in api.get(url).json()] == [1]
    assert api.post(f"{url}/retry", json={}).json() == {"queued": 1}


def test_a_regular_scan_settles_a_failed_scan_of_everything_by_the_owner(library: Library):
    library.source(RECORDINGS).created_at = clock.now() - timedelta(hours=1)
    request_scan(library.db, ScanRequest(), by_owner=True)
    fail_waiting_scan(library)
    assert len(find_jobs(library.db, limit=10, only_needing_attention=True)) == 1

    enqueue_periodic_jobs()
    library.work()

    assert find_jobs(library.db, limit=10, only_needing_attention=True) == []


def test_a_source_that_was_away_at_its_first_scan_is_scanned_when_it_is_back(shares: Library):
    shares.move(RECORDINGS, "aside")
    shares.scan(RECORDINGS)
    assert shares.source(RECORDINGS).health == "offline"
    shares.move("aside", RECORDINGS)

    enqueue(shares.db, REACHABILITY_KIND, ReachabilityRequest(), dedupe_key="library", requested_by=APP)
    shares.work()

    assert shares.source(RECORDINGS).health == "healthy"
    assert shares.run(RECORDINGS).trigger == "returned"


def test_a_year_that_comes_back_is_scanned_without_asking(library: Library):
    library.move("Recordings/2024", "aside")
    library.scan()
    library.move("aside", "Recordings/2024")

    enqueue(library.db, REACHABILITY_KIND, ReachabilityRequest(), dedupe_key="library", requested_by=APP)
    library.work()

    assert library.dataset("Recordings/2024").health == "healthy"


# ---------------------------------------------------------------- hiding


def test_hiding_is_one_event_and_can_be_undone(api: TestClient, library: Library):
    ids = [str(library.entry_id(path)) for path in (SESSION_2, LOOKOUT)]

    hidden = api.post("/api/sources/files/hide", json={"entry_ids": ids, "hidden": True}).json()
    assert all(item["hidden_at"] for item in hidden["items"])
    parent, *children = library.events("file.hidden")
    assert [child.parent_event_id for child in children] == [parent.id, parent.id]

    shown = api.post("/api/sources/files/hide", json={"entry_ids": ids, "hidden": False}).json()
    assert not any(item["hidden_at"] for item in shown["items"])


def test_a_bulk_action_is_refused_as_a_whole(api: TestClient, library: Library):
    known = str(library.entry_id(SESSION_2))

    unknown = api.post("/api/sources/files/hide", json={"entry_ids": [known, str(uuid4())], "hidden": True})
    too_many = api.post(
        "/api/sources/files/hide", json={"entry_ids": [str(uuid4()) for _ in range(501)], "hidden": True}
    )

    assert (unknown.status_code, too_many.status_code) == (404, 422)
    assert library.entry(SESSION_2).hidden_at is None


# ---------------------------------------------------------------- moves, versions


def test_a_renamed_year_is_joined_through_the_api(api: TestClient, library: Library):
    entry_id = library.entry_id(SESSION_2)
    library.move("Recordings/2024", "Recordings/2024 old")
    library.scan()

    assert len(api.get("/api/sources/matches").json()["items"]) == 4
    [group] = api.get("/api/sources/matches/folders").json()["items"]
    decision = {
        "folder_id": group["folder_id"],
        "other_folder_id": group["other_folder_id"],
        "decision": "accepted",
    }
    assert api.post("/api/sources/matches/folders/decide", json=decision).json() == {"decided": 4}

    library.db.expire_all()
    assert library.entry_id(SESSION_2.replace("2024", "2024 old")) == entry_id
    assert "2024" not in [year["relative_path"] for year in sources(api)[RECORDINGS]["datasets"]]


def test_the_versions_of_a_replaced_file_are_listed(api: TestClient, library: Library):
    entry_id = library.entry_id(SESSION_2)
    library.write(SESSION_2, b"another recording")
    library.scan()

    versions = api.get(f"/api/sources/files/{entry_id}/versions").json()["items"]

    assert [version["is_current"] for version in versions] == [True, False]


# ---------------------------------------------------------------- work


def add_job(library: Library, state: str, kind: str = "media.probe", **values) -> Job:
    values.setdefault("dedupe_key", str(uuid4()))
    job = Job(
        kind=kind,
        payload={},
        state=state,
        resource="media",
        max_attempts=3,
        requested_by="app",
        source_id=library.source(RECORDINGS).id,
        **values,
    )
    library.db.add(job)
    library.db.flush()

    return job


def test_work_is_counted_and_retried_per_kind(api: TestClient, library: Library):
    source_id = library.source(RECORDINGS).id
    failure: dict[str, Any] = {
        "error_code": "damaged",
        "error_detail": "The file cannot be read.",
        "finished_at": clock.now(),
        "target_type": "entry",
        "target_id": str(library.entry_id(SESSION_2)),
    }
    add_job(library, "queued")
    failed = add_job(library, "failed", **failure)
    other = add_job(library, "failed", kind="documents.read", **failure)
    # Asked for again since, and done: no longer a failure to show.
    old = add_job(library, "failed", dedupe_key="again", **failure)
    old.finished_at = clock.now() - timedelta(hours=1)
    add_job(library, "succeeded", dedupe_key="again", finished_at=clock.now())

    work = {item["kind"]: item for item in api.get(f"/api/sources/{source_id}/work").json()}
    assert (work["media.probe"]["waiting"], work["media.probe"]["failed"]) == (1, 1)
    [shown] = work["media.probe"]["failures"]
    assert (shown["file_name"], shown["error_detail"]) == ("Session 2.mp4", "The file cannot be read.")

    retry = api.post(f"/api/sources/{source_id}/work/retry", json={"kind": "media.probe"})
    library.db.expire_all()
    assert (retry.json(), failed.state, other.state) == ({"queued": 1}, "queued", "failed")

    api.post(f"/api/sources/{source_id}/work/retry", json={})
    library.db.expire_all()
    assert (other.state, old.state) == ("queued", "failed")


# ---------------------------------------------------------------- starting the app


def test_the_demo_registers_its_sources_once(committed_database, shares_on_disk, monkeypatch):
    for _ in range(2):
        with TestClient(create_app(), base_url="https://runback.test"):
            pass

    with session_scope() as db:
        assert set(db.scalars(select(Source.root_path))) == {RECORDINGS, ARCHIVE}
        assert db.scalar(select(func.count()).select_from(Job)) == 1
        assert db.scalar(select(func.count()).select_from(ActivityEvent)) == 2


@pytest.fixture
def shares_on_disk(stores) -> None:
    build_demo_library(new_demo_volume(stores / "sources"), get_settings().demo_fixtures_dir, "mixed-smb")
