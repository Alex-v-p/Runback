"""The routes, the check-up list and the background jobs, through the app."""

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.core import clock
from runback.games import frames
from runback.games.models import Rendition
from runback.games.pairs import ALIGNMENT_JOB, AcceptedPair, accept_pairs
from runback.games.service import on_content_ready
from runback.jobs.models import Job
from runback.media.contracts import MediaToolError
from runback.sources.local import LocalFileSource
from runback.sources.models import Content, Entry
from tests.conftest import FIXTURES
from tests.games.library import Library


@pytest.fixture
def files(library: Library) -> dict[str, Entry]:
    found = {
        path: library.file(path, seconds=60)
        for path in (
            "2024/Moon Ink/take 2.mp4",
            "2024/Moon Ink/take 10.mp4",
            "2024/Moon Ink/Small/take 10.mp4",
            "2024/Moon Ink/2023-12-31 20-00-00.mp4",
            "Loose/MoonInk best.mp4",
        )
    }
    library.refresh()

    return found


def get(client: TestClient, path: str, **params: Any) -> Any:
    response = client.get(f"/api{path}", params=params)
    assert response.status_code == 200, response.text

    return response.json()


def send(client: TestClient, method: str, path: str, body: Any = None) -> Any:
    response = client.request(method, f"/api{path}", json=body)
    assert response.status_code in (200, 201, 202), response.text

    return response.json()


def test_recordings_of_a_game_come_in_pages_in_natural_order(
    signed_in_client: TestClient, library: Library, files: dict[str, Entry]
):
    path = f"/games/{library.game('Moon Ink').id}/recordings"
    first = get(signed_in_client, path, limit=2)
    rest = get(signed_in_client, path, limit=2, cursor=first["next_cursor"])
    names = [item["title"] for item in (*first["items"], *rest["items"])]

    assert first["total"] == 4
    assert names == ["take 2.mp4", "take 10.mp4", "take 10.mp4", "2023-12-31 20-00-00.mp4"]
    assert rest["next_cursor"] is None


def test_a_cursor_of_another_list_is_refused(
    signed_in_client: TestClient, library: Library, files: dict[str, Entry]
):
    path = f"/games/{library.game('Moon Ink').id}/recordings"
    cursor = get(signed_in_client, path, limit=1)["next_cursor"]
    response = signed_in_client.get(f"/api{path}", params={"sort": "name", "cursor": cursor})

    assert (response.status_code, response.json()["code"]) == (400, "invalid_cursor")


def test_a_cursor_of_the_opposite_order_is_refused(
    signed_in_client: TestClient, library: Library, files: dict[str, Entry]
):
    path = f"/games/{library.game('Moon Ink').id}/recordings"
    cursor = get(signed_in_client, path, limit=1, sort="oldest")["next_cursor"]
    response = signed_in_client.get(f"/api{path}", params={"sort": "newest", "cursor": cursor})

    assert (response.status_code, response.json()["code"]) == (400, "invalid_cursor")


def test_a_correction_on_a_year_folder_covers_what_has_no_closer_one(
    signed_in_client: TestClient, library: Library, files: dict[str, Entry]
):
    year, closer = library.folder("2024"), library.folder("2024/Moon Ink/Small")
    outside = files["Loose/MoonInk best.mp4"]
    moon_ink = {"game_id": str(library.game("Moon Ink").id)}
    send(
        signed_in_client,
        "POST",
        "/game-corrections",
        {"scope": "folder", "ids": [str(closer.id)], "game": moon_ink},
    )
    request = {"scope": "folder", "ids": [str(year.id)], "game": {"new_title": "Paper Summit"}}
    preview = send(signed_in_client, "POST", "/game-corrections/preview", request)
    send(signed_in_client, "POST", "/game-corrections", request)

    assert (preview["covered_files"], preview["changed_files"], preview["kept_files"]) == (4, 3, 1)
    assert library.title(files["2024/Moon Ink/take 2.mp4"]) == "Paper Summit"
    assert library.title(files["2024/Moon Ink/Small/take 10.mp4"]) == "Moon Ink"
    assert library.title(outside) is None


def test_a_correction_is_undone_from_the_history(
    signed_in_client: TestClient, library: Library, files: dict[str, Entry]
):
    video = files["2024/Moon Ink/take 2.mp4"]
    request = {"scope": "entry", "ids": [str(video.id)], "game": {"new_title": "Paper Summit"}}
    saved = send(signed_in_client, "POST", "/game-corrections", request)
    before_undo = library.title(video)
    send(signed_in_client, "POST", f"/activity/{saved['event_id']}/undo")

    assert before_undo == "Paper Summit"
    assert library.title(video) == "Moon Ink"


def test_an_undo_says_how_many_recordings_are_not_back(
    signed_in_client: TestClient, library: Library, files: dict[str, Entry]
):
    recording = library.recording(files["2024/Moon Ink/take 2.mp4"])
    path = f"/games/{library.game('Moon Ink').id}/organisation"
    plan = {
        "revision": get(signed_in_client, path)["revision"],
        "playthroughs": [{"title": "Mine", "recording_ids": [str(recording.id)]}],
    }
    send(signed_in_client, "PUT", path, plan)
    folder = library.folder("2024/Moon Ink")
    request = {"scope": "folder", "ids": [str(folder.id)], "game": {"new_title": "Paper Summit"}}
    saved = send(signed_in_client, "POST", "/game-corrections", request)
    parts = get(signed_in_client, f"/activity/{saved['event_id']}")["parts"]
    place = next(part for part in parts if part["target_id"] == str(recording.id))

    # The correction still stands, so the recording does not fit in the playthrough.
    only_place = send(signed_in_client, "POST", f"/activity/{place['id']}/undo")
    whole = send(signed_in_client, "POST", f"/activity/{saved['event_id']}/undo")

    assert [undone["recordings_not_back"] for undone in (only_place, whole)] == [1, 0]
    assert get(signed_in_client, f"/activity/{only_place['id']}")["recordings_not_back"] == 1
    assert get(signed_in_client, f"/activity/{saved['event_id']}")["recordings_not_back"] is None


def test_a_preview_counts_and_changes_nothing(
    signed_in_client: TestClient, library: Library, files: dict[str, Entry]
):
    folder = library.folder("2024/Moon Ink")
    kept = files["2024/Moon Ink/take 2.mp4"]
    moon_ink = {"game_id": str(library.game("Moon Ink").id)}
    send(
        signed_in_client,
        "POST",
        "/game-corrections",
        {"scope": "entry", "ids": [str(kept.id)], "game": moon_ink},
    )
    request = {"scope": "folder", "ids": [str(folder.id)], "game": {"new_title": "Paper Summit"}}
    preview = send(signed_in_client, "POST", "/game-corrections/preview", request)

    assert (preview["covered_files"], preview["changed_files"], preview["kept_files"]) == (4, 3, 1)
    assert [game["title"] for game in get(signed_in_client, "/games")["items"]] == ["Moon Ink"]
    assert len(get(signed_in_client, "/game-corrections")) == 1

    saved = send(signed_in_client, "POST", "/game-corrections", request)
    assert saved["changed_files"] == 3


def test_a_request_with_two_answers_is_refused(signed_in_client: TestClient, files: dict[str, Entry]):
    entry_id = str(files["2024/Moon Ink/take 2.mp4"].id)
    game = {"new_title": "Paper Summit", "not_a_game": True}
    response = signed_in_client.post(
        "/api/game-corrections", json={"scope": "entry", "ids": [entry_id], "game": game}
    )

    assert response.status_code == 422


def test_not_a_game_is_an_answer(signed_in_client: TestClient, files: dict[str, Entry], library: Library):
    entry = files["Loose/MoonInk best.mp4"]
    request = {"scope": "entry", "ids": [str(entry.id)], "game": {"not_a_game": True}}
    send(signed_in_client, "POST", "/game-corrections", request)
    questions = get(signed_in_client, "/check-up", kind="unknown_game")

    assert questions["items"] == []
    assert library.recording(entry).game_origin == "owner"


def test_the_check_up_lists_open_questions_until_they_are_put_away(
    signed_in_client: TestClient, files: dict[str, Entry]
):
    page = get(signed_in_client, "/check-up")
    assert page["counts"] == {"possible_copy": 1, "uncertain_date": 1, "unknown_game": 1}

    keys = [item["key"] for item in page["items"] if item["kind"] == "uncertain_date"]
    send(signed_in_client, "POST", "/check-up/dismiss", {"keys": keys})
    assert "uncertain_date" not in get(signed_in_client, "/check-up")["counts"]
    assert get(signed_in_client, "/check-up", dismissed=True)["counts"] == {"uncertain_date": 1}

    send(signed_in_client, "POST", "/check-up/bring-back", {"keys": keys})
    assert "uncertain_date" in get(signed_in_client, "/check-up")["counts"]


def test_a_correction_on_an_earlier_version_is_offered_not_applied(
    signed_in_client: TestClient, library: Library, files: dict[str, Entry]
):
    entry = files["2024/Moon Ink/take 2.mp4"]
    request = {
        "scope": "recording",
        "ids": [str(library.recording(entry).id)],
        "game": {"new_title": "Paper Summit"},
    }
    send(signed_in_client, "POST", "/game-corrections", request)
    library.replace_bytes(entry, seconds=90)
    library.refresh()
    (question,) = get(signed_in_client, "/check-up", kind="correction_on_earlier_version")["items"]
    assert library.title(entry) == "Moon Ink"

    rule_id = question["correction"]["id"]
    send(
        signed_in_client,
        "POST",
        f"/game-corrections/{rule_id}/carry-over",
        {"entry_id": question["entry_id"]},
    )
    assert library.title(entry) == "Paper Summit"
    assert get(signed_in_client, "/check-up", kind="correction_on_earlier_version")["items"] == []


def test_a_correction_whose_folder_is_gone_is_listed(
    signed_in_client: TestClient, library: Library, files: dict[str, Entry]
):
    folder = library.folder("2024/Moon Ink/Small")
    moon_ink = {"game_id": str(library.game("Moon Ink").id)}
    request = {"scope": "folder", "ids": [str(folder.id)], "game": moon_ink}
    send(signed_in_client, "POST", "/game-corrections", request)
    folder.presence = "missing"
    library.refresh()

    (question,) = get(signed_in_client, "/check-up", kind="correction_without_folder")["items"]
    assert question["correction"]["applies"] is False


def test_offline_files_stay_listed_and_say_so(
    signed_in_client: TestClient, library: Library, files: dict[str, Entry]
):
    library.dataset("Recordings", "2024/x").health = "offline"
    library.db.flush()
    detail = get(signed_in_client, f"/games/{library.game('Moon Ink').id}")

    assert (detail["recordings"], detail["away_files"]) == (4, 4)
    assert [year["health"] for year in detail["by_year"]] == ["offline"]


def test_hidden_files_leave_every_list(
    signed_in_client: TestClient, library: Library, files: dict[str, Entry]
):
    for path, entry in files.items():
        if path != "2024/Moon Ink/take 2.mp4":
            entry.hidden_at = clock.now()

    library.refresh()
    (game,) = get(signed_in_client, "/games")["items"]

    assert (game["recordings"], game["recorded_time"]["recordings"]) == (1, 4)
    assert get(signed_in_client, f"/games/{game['id']}/recordings")["total"] == 1
    assert get(signed_in_client, "/recordings/new")["total"] == 1
    assert get(signed_in_client, "/recordings/without-game")["total"] == 0
    assert get(signed_in_client, "/copy-suggestions") == []
    assert get(signed_in_client, "/check-up")["counts"] == {}


# ---------------------------------------------------------------- background work


def test_a_new_video_has_a_recording_at_once_and_a_game_after_the_job(
    db: Session, library: Library, run_jobs: Callable[[], int]
):
    entry = library.file("2024/Moon Ink/take 1.mp4", seconds=60)
    content = db.get_one(Content, entry.content_id)

    for _ in range(2):
        on_content_ready(db, content, entry)

    recording = library.recording(entry)
    assert recording.game_id is None

    db.commit()
    assert run_jobs() == 1
    db.expire_all()

    assert library.title(entry) == "Moon Ink"
    assert library.recording(entry).id == recording.id


@pytest.fixture
def real_videos(library: Library, stores: Path) -> dict[str, Entry]:
    """Synthetic demo videos on disk, filed as an original with one real and one false copy."""
    if shutil.which("ffmpeg") is None:
        pytest.skip("needs ffmpeg")

    videos = {
        "2024/Moon Ink/take 1.mp4": "source/run-2.mp4",
        "2024/Moon Ink/Small/take 1.mp4": "derived/second-run-mobile.mp4",
        "2024/Moon Ink/take 2.mp4": "source/run-1.mp4",
        "2024/Moon Ink/Small/take 2.mp4": "source/run-3.mp4",
    }
    files: dict[str, Entry] = {}

    for path, video in videos.items():
        target = stores / "sources" / "Recordings" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(FIXTURES / "generated" / video, target)
        files[path] = _describe(library, path, target)

    library.refresh()

    return files


def _describe(library: Library, path: str, file: Path) -> Entry:
    """With the size and time that the scanner would have saved."""
    entry = library.file(path, seconds=32)
    facts = LocalFileSource(file.parent).stat(file.name)
    entry.size_bytes, entry.modified_at = facts.size_bytes, facts.modified_at
    library.db.get_one(Content, entry.content_id).size_bytes = facts.size_bytes
    library.db.flush()

    return entry


def test_the_pictures_confirm_a_real_copy_and_refuse_a_false_one(
    db: Session, library: Library, real_videos: dict[str, Entry], run_jobs: Callable[[], int]
):
    accept_pairs(db, [AcceptedPair(item) for item in library.candidate_ids()])
    db.commit()
    assert run_jobs() == 2
    db.expire_all()

    def alignment(path: str) -> tuple[str, int | None]:
        content_id = real_videos[path].content_id
        rendition = db.scalars(select(Rendition).where(Rendition.content_id == content_id)).one()
        return rendition.alignment, rendition.offset_ms

    assert alignment("2024/Moon Ink/Small/take 1.mp4") == ("verified", 0)
    assert alignment("2024/Moon Ink/Small/take 2.mp4") == ("rejected", None)


def test_an_offline_copy_is_reported_as_not_checked(
    db: Session, library: Library, files: dict[str, Entry], run_jobs: Callable[[], int]
):
    accept_pairs(db, [AcceptedPair(item) for item in library.candidate_ids()])
    library.source("Recordings").health = "offline"
    db.commit()
    run_jobs()
    db.expire_all()
    content_id = files["2024/Moon Ink/Small/take 10.mp4"].content_id
    rendition = db.scalars(select(Rendition).where(Rendition.content_id == content_id)).one()

    assert rendition.alignment == "unverified"
    assert "offline" in (rendition.evidence or {})["reason"]


def test_a_check_that_cannot_open_the_files_keeps_the_earlier_result(
    db: Session, library: Library, files: dict[str, Entry], run_jobs: Callable[[], int]
):
    accept_pairs(db, [AcceptedPair(item) for item in library.candidate_ids()])
    content_id = files["2024/Moon Ink/Small/take 10.mp4"].content_id
    rendition = db.scalars(select(Rendition).where(Rendition.content_id == content_id)).one()
    rendition.alignment, rendition.offset_ms = "verified", 40
    rendition.evidence = {"checked_by": "app", "reason": "The pictures match.", "compared": True}
    library.source("Recordings").health = "offline"
    db.commit()
    assert run_jobs() == 1
    db.expire_all()

    assert (rendition.alignment, rendition.offset_ms) == ("verified", 40)
    assert (rendition.evidence or {})["reason"] == "The pictures match."


def test_a_failing_share_is_no_evidence_about_a_copy(
    db: Session,
    library: Library,
    real_videos: dict[str, Entry],
    run_jobs: Callable[[], int],
    monkeypatch: pytest.MonkeyPatch,
):
    def fail(*_arguments: object, **_options: object) -> None:
        raise MediaToolError("source_unreadable", "The file could not be read.")

    monkeypatch.setattr(frames, "extract_frame", fail)
    accept_pairs(db, [AcceptedPair(item) for item in library.candidate_ids()])
    db.commit()
    run_jobs()
    db.expire_all()

    checks = db.scalars(select(Job).where(Job.kind == ALIGNMENT_JOB)).all()
    copies = db.scalars(select(Rendition).where(Rendition.home_recording_id.is_not(None))).all()

    assert {(job.state, job.error_code) for job in checks} == {("queued", "source_unreadable")}
    assert {(copy.alignment, copy.evidence is None) for copy in copies} == {("unverified", True)}
