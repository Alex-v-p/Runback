"""What the player gets over HTTP."""

import io
import os
import shutil
import subprocess
from array import array
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent
from runback.demo import edge_cases_video as edge_cases
from runback.jobs.models import Job
from runback.media import service, store
from runback.media.contracts import MediaToolError
from runback.media.ffmpeg import FFmpegTools
from tests.media.conftest import RECOVERED_MKV, RUN_2, RUN_4_DAMAGED


@pytest.fixture
def add_checked(add_video: Callable[..., UUID], run_jobs: Callable[[], int]) -> Callable[..., str]:
    def add(original: Path, name: str | None = None) -> str:
        content_id = add_video(original, name)
        run_jobs()

        return f"/api/media/{content_id}"

    return add


def actions(db: Session) -> list[str]:
    return list(db.scalars(select(ActivityEvent.action).order_by(ActivityEvent.occurred_at)))


# ---------------------------------------------------------------- the original


def test_the_original_is_sent_byte_for_byte(signed_in_client: TestClient, add_video):
    data = RUN_2.read_bytes()
    address = f"/api/media/{add_video(RUN_2)}/file"

    whole = signed_in_client.get(address)
    assert (whole.status_code, whole.content) == (200, data)
    assert whole.headers["content-type"] == "video/mp4"
    assert whole.headers["accept-ranges"] == "bytes"

    part = signed_in_client.get(address, headers={"Range": "bytes=17-64"})
    assert (part.status_code, part.content) == (206, data[17:65])
    assert part.headers["content-range"] == f"bytes 17-64/{len(data)}"

    unchanged = signed_in_client.get(address, headers={"If-None-Match": whole.headers["etag"]})
    assert unchanged.status_code == 304
    assert signed_in_client.head(address).headers["content-length"] == str(len(data))


def test_the_end_of_the_file_is_not_an_unavailable_source(
    db: Session, signed_in_client: TestClient, add_video, library_source
):
    source, _ = library_source
    address = f"/api/media/{add_video(RUN_4_DAMAGED)}/file"

    after_the_end = signed_in_client.get(address, headers={"Range": "bytes=99017-"})
    assert after_the_end.status_code == 416
    assert after_the_end.headers["content-range"] == "bytes */99017"

    source.health = "offline"
    db.commit()

    offline = signed_in_client.get(address, headers={"Range": "bytes=0-9"})
    assert (offline.status_code, offline.json()["code"]) == (503, "file_offline")


def test_details_and_pictures_stay_when_the_source_is_away(
    db: Session, signed_in_client: TestClient, add_checked, run_jobs, library_source
):
    source, _ = library_source
    address = add_checked(RUN_2)
    source.health = "offline"
    db.commit()

    details = signed_in_client.get(address).json()
    assert details["availability"] == "offline"
    assert details["duration_ms"] == 32_000
    assert signed_in_client.get(f"{address}/thumbnail").status_code == 200

    source.health = "healthy"
    db.commit()

    assert signed_in_client.get(address).json()["availability"] == "available"
    assert run_jobs() == 0


def test_a_replaced_file_is_not_shown_under_the_old_content(
    signed_in_client: TestClient, add_video, stores: Path
):
    address = f"/api/media/{add_video(RUN_2)}/file"
    file = stores / "sources" / "Videos" / RUN_2.name
    os.utime(file, (1, 1))

    answer = signed_in_client.get(address)

    assert (answer.status_code, answer.json()["code"]) == (409, "file_changed")


@pytest.mark.parametrize("name", ["page.html", "page.mp4"])
def test_a_web_page_is_only_a_download(
    signed_in_client: TestClient, add_video, edge_library: Path, name: str
):
    address = f"/api/media/{add_video(edge_library / edge_cases.DISGUISED_WEB_PAGE, name)}/file"

    answer = signed_in_client.get(address)

    assert answer.headers["content-type"] == "application/octet-stream"
    assert answer.headers["content-disposition"] == f"attachment; filename*=UTF-8''{name}"
    assert answer.headers["x-content-type-options"] == "nosniff"


def test_the_original_can_be_downloaded_under_its_own_name(signed_in_client: TestClient, add_video):
    address = f"/api/media/{add_video(RUN_2, 'Été "1"; x.mp4')}/file"

    answer = signed_in_client.get(address, params={"download": True})

    expected = "attachment; filename*=UTF-8''%C3%89t%C3%A9%20%221%22%3B%20x.mp4"
    assert answer.headers["content-disposition"] == expected


@pytest.mark.parametrize("reference", ["..", "%2e%2e%2f%2e%2e", "%2Fetc%2Fpasswd", "Videos%2Frun-2.mp4"])
def test_only_ids_are_accepted(signed_in_client: TestClient, reference: str):
    assert signed_in_client.get(f"/api/media/{reference}/file").status_code in (404, 422)


def test_a_link_that_leads_out_is_refused(
    signed_in_client: TestClient, add_video, stores: Path, tmp_path: Path
):
    address = f"/api/media/{add_video(RUN_2)}/file"
    outside = tmp_path / "outside.mp4"
    file = stores / "sources" / "Videos" / RUN_2.name
    shutil.copy2(file, outside)
    file.unlink()
    file.symlink_to(outside)

    assert signed_in_client.get(address).status_code == 503


def test_an_unknown_video(signed_in_client: TestClient):
    for path in ("", "/file", "/thumbnail", "/seek-sheets", "/frames"):
        assert signed_in_client.get(f"/api/media/{uuid4()}{path}").status_code == 404


# ---------------------------------------------------------------- details


def test_details_of_a_video_that_is_not_checked_yet(signed_in_client: TestClient, add_video):
    details = signed_in_client.get(f"/api/media/{add_video(RUN_2)}").json()

    assert details["state"] == "pending"
    assert details["playback"] is None
    assert details["ranges"] == []


def test_details_list_tracks_chapters_and_ranges(
    signed_in_client: TestClient, add_checked, edge_library: Path
):
    tracks = signed_in_client.get(add_checked(edge_library / edge_cases.TWO_SOUND_TRACKS)).json()
    assert [(track["name"], track["channels"]) for track in tracks["audio_tracks"]] == [
        ("Game", 1),
        ("Voice chat", 1),
    ]
    assert [version["kind"] for version in tracks["playback"]["versions"]] == ["original", "preview"]

    chapters = signed_in_client.get(add_checked(edge_library / edge_cases.WITH_CHAPTERS)).json()["chapters"]
    assert [chapter["title"] for chapter in chapters] == ["Harbour", "The lighthouse", "Storm"]

    damaged = signed_in_client.get(add_checked(RUN_4_DAMAGED)).json()
    assert damaged["duration_ms"] == 12_000
    assert damaged["readable_until_ms"] == damaged["ranges"][-1]["start_ms"] <= 8000
    assert damaged["full_check"]["state"] == "ready"


def test_seek_sheets_say_when_each_frame_appears(signed_in_client: TestClient, add_checked):
    address = add_checked(RUN_2)

    sheets = signed_in_client.get(f"{address}/seek-sheets").json()
    [sheet] = sheets["sheets"]
    assert (sheet["state"], sheet["columns"], sheets["interval_ms"]) == ("ready", 10, 1000)
    assert sheet["frames"][9] == 9000

    picture = signed_in_client.get(f"{address}/seek-sheets/0")
    assert picture.headers["content-type"] == "image/jpeg"
    with Image.open(io.BytesIO(picture.content)) as image:
        assert image.width == 10 * sheet["frame_width"]


def test_asking_for_a_deleted_picture_brings_it_back(
    signed_in_client: TestClient, add_checked, run_jobs, stores: Path
):
    address = add_checked(RUN_2)
    shutil.rmtree(stores / "derived" / "media")

    assert signed_in_client.get(f"{address}/thumbnail").json()["code"] == "picture_not_ready"
    run_jobs()

    assert signed_in_client.get(f"{address}/thumbnail").status_code == 200
    assert signed_in_client.get(f"{address}/seek-sheets/0").status_code == 200


def test_looking_at_a_video_does_not_repeat_failed_work(
    db: Session, signed_in_client: TestClient, add_video, run_jobs, monkeypatch
):
    def hang(*_arguments: object, **_options: object) -> None:
        raise MediaToolError("tool_timeout", "Too slow.")

    monkeypatch.setattr(FFmpegTools, "extract_frame", hang)
    address = f"/api/media/{add_video(RUN_2)}"
    run_jobs()

    assert signed_in_client.get(address).json()["thumbnail"] == "failed"
    assert signed_in_client.get(f"{address}/thumbnail").status_code == 404
    assert run_jobs() == 0


def test_the_owner_can_ask_for_a_full_check_once(db: Session, signed_in_client: TestClient, add_checked):
    address = add_checked(RUN_2)
    assert signed_in_client.get(address).json()["full_check"]["state"] == "not_made"

    first = signed_in_client.post(f"{address}/full-check")
    second = signed_in_client.post(f"{address}/full-check")

    assert first.status_code == 202
    assert first.json() == second.json()
    assert signed_in_client.get(address).json()["full_check"]["state"] == "waiting"
    assert actions(db) == ["media.full_check_requested"]


# ---------------------------------------------------------------- versions for the browser


def test_a_version_of_a_matroska_file(
    db: Session, signed_in_client: TestClient, add_checked, run_jobs, tools: FFmpegTools, tmp_path: Path
):
    address = add_checked(RECOVERED_MKV)
    [version] = signed_in_client.get(address).json()["playback"]["versions"]
    assert (version["kind"], version["picture"], version["state"]) == ("preview", "unchanged", "not_made")
    assert version["estimated_bytes"] == RECOVERED_MKV.stat().st_size

    first = signed_in_client.post(f"{address}/previews", json={})
    second = signed_in_client.post(f"{address}/previews", json={})
    assert (first.status_code, first.json()["state"]) == (202, "waiting")
    assert first.json() == second.json()
    run_jobs()

    [version] = signed_in_client.get(address).json()["playback"]["versions"]
    assert version["state"] == "ready"
    answer = signed_in_client.get(f"/api/media/previews/{version['preview_id']}/file")
    assert answer.headers["content-type"] == "video/mp4"
    assert len(answer.content) == version["size_bytes"]

    (tmp_path / "made.mp4").write_bytes(answer.content)
    assert tools.probe(tmp_path / "made.mp4").duration_ms == pytest.approx(11_478, abs=300)
    # The original stays available.
    assert signed_in_client.get(f"{address}/file").content == RECOVERED_MKV.read_bytes()
    assert actions(db) == ["media.preview_requested", "work.finished"]


def main_tone(video: Path) -> float:
    """In Hz: a pure tone crosses zero twice per wave."""
    command = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(video),
        "-ss",
        "1",
        "-t",
        "2",
        "-ac",
        "1",
        "-f",
        "s16le",
        "-",
    ]
    samples = array("h", subprocess.run(command, capture_output=True, check=True).stdout)
    crossings = sum((one < 0) != (following < 0) for one, following in pairwise(samples))

    return crossings / 2 / 2


def test_another_sound_track_keeps_the_picture(
    signed_in_client: TestClient,
    add_checked,
    run_jobs,
    tools: FFmpegTools,
    edge_library: Path,
    tmp_path: Path,
):
    address = add_checked(edge_library / edge_cases.TWO_SOUND_TRACKS)
    other = signed_in_client.get(address).json()["audio_tracks"][1]["index"]

    signed_in_client.post(f"{address}/previews", json={"audio_track": other})
    run_jobs()

    version = signed_in_client.get(address).json()["playback"]["versions"][1]
    assert (version["state"], version["picture"], version["audio_track"]) == ("ready", "unchanged", other)

    made = tmp_path / "made.mp4"
    made.write_bytes(signed_in_client.get(f"/api/media/previews/{version['preview_id']}/file").content)
    assert tools.probe(made).audio_track_count == 1
    assert main_tone(made) == pytest.approx(880, abs=20)


def test_a_codec_that_browsers_refuse_gets_a_labelled_version(
    signed_in_client: TestClient, add_checked, run_jobs, edge_library: Path
):
    address = add_checked(edge_library / edge_cases.IN_HEVC)
    signed_in_client.post(f"{address}/previews", json={})
    run_jobs()

    [version] = signed_in_client.get(address).json()["playback"]["versions"]
    assert (version["state"], version["picture"], version["height"]) == ("ready", "converted", 180)


def test_no_version_is_made_when_it_is_not_needed_or_does_not_fit(
    signed_in_client: TestClient, add_checked, monkeypatch
):
    address = add_checked(RUN_2)
    assert signed_in_client.post(f"{address}/previews", json={}).json()["code"] == "preview_not_needed"
    assert signed_in_client.post(f"{address}/previews", json={"audio_track": 7}).status_code == 400

    monkeypatch.setattr(store, "free_bytes", lambda _root: 1000)
    refused = signed_in_client.post(f"{address}/previews", json={"convert_picture": True})
    assert (refused.status_code, refused.json()["code"]) == (507, "not_enough_space")


def test_a_failed_version_is_never_offered(
    db: Session, signed_in_client: TestClient, add_checked, run_jobs, monkeypatch, stores: Path
):
    def make_half_a_video(_tools, _video, output: Path, _plan, **_limits: float) -> None:
        output.write_bytes(RUN_2.read_bytes()[:100_000])

    address = add_checked(RECOVERED_MKV)
    monkeypatch.setattr(FFmpegTools, "make_preview", make_half_a_video)
    preview = signed_in_client.post(f"{address}/previews", json={}).json()
    run_jobs()

    assert signed_in_client.get(f"/api/media/previews/{preview['preview_id']}/file").status_code == 404
    [version] = signed_in_client.get(address).json()["playback"]["versions"]
    assert version["state"] == "failed"
    assert list((stores / "derived").rglob("*.mp4")) == []
    assert db.scalars(select(Job.state).where(Job.kind == service.PREVIEW_JOB)).one() == "failed"


# ---------------------------------------------------------------- saved pictures


def test_a_picture_is_kept_at_full_size(
    db: Session, signed_in_client: TestClient, add_checked, run_jobs, stores: Path
):
    address = add_checked(RUN_2)

    first = signed_in_client.post(f"{address}/frames", json={"at_ms": 9000}).json()
    second = signed_in_client.post(f"{address}/frames", json={"at_ms": 9000}).json()
    assert first["id"] == second["id"]
    run_jobs()

    saved = signed_in_client.get(f"/api/media/frames/{first['id']}").json()
    assert (saved["state"], saved["frame_ms"], saved["width"], saved["height"]) == ("ready", 9000, 480, 270)
    assert signed_in_client.get(f"{address}/frames").json()["items"] == [saved]

    picture = signed_in_client.get(f"/api/media/frames/{first['id']}/file", params={"download": True})
    assert picture.headers["content-type"] == "image/png"
    assert "frame-9000.png" in picture.headers["content-disposition"]
    with Image.open(io.BytesIO(picture.content)) as image:
        assert image.size == (480, 270)

    # Not in a store that may be cleared.
    assert len(list((stores / "saved").rglob("*.png"))) == 1
    assert actions(db) == ["media.frame_saved"]


def test_a_removed_picture_can_be_put_back(db: Session, signed_in_client: TestClient, add_checked, run_jobs):
    address = add_checked(RUN_2)
    frame_id = signed_in_client.post(f"{address}/frames", json={"at_ms": 9000}).json()["id"]
    run_jobs()

    signed_in_client.delete(f"/api/media/frames/{frame_id}")
    assert signed_in_client.get(f"/api/media/frames/{frame_id}/file").status_code == 404
    assert signed_in_client.get(f"{address}/frames").json()["items"] == []

    signed_in_client.post(f"/api/media/frames/{frame_id}/restore")
    assert signed_in_client.get(f"/api/media/frames/{frame_id}/file").status_code == 200

    events = db.scalars(select(ActivityEvent).order_by(ActivityEvent.occurred_at)).all()
    assert [event.action for event in events] == [
        "media.frame_saved",
        "media.frame_removed",
        "media.frame_restored",
    ]
    assert events[2].corrects_event_id == events[1].id


def test_a_picture_that_was_saved_again_is_not_put_back(signed_in_client: TestClient, add_checked, run_jobs):
    address = add_checked(RUN_2)
    frame_id = signed_in_client.post(f"{address}/frames", json={"at_ms": 9000}).json()["id"]
    run_jobs()
    signed_in_client.delete(f"/api/media/frames/{frame_id}")
    signed_in_client.post(f"{address}/frames", json={"at_ms": 9000})

    answer = signed_in_client.post(f"/api/media/frames/{frame_id}/restore")

    assert (answer.status_code, answer.json()["code"]) == (409, "frame_saved_again")


@pytest.mark.parametrize(("at_ms", "status"), [(10_000, 409), (12_001, 400), (-1, 422)])
def test_there_is_no_picture_where_there_is_no_video(
    signed_in_client: TestClient, add_checked, at_ms: int, status: int
):
    address = add_checked(RUN_4_DAMAGED)

    assert signed_in_client.post(f"{address}/frames", json={"at_ms": at_ms}).status_code == status
