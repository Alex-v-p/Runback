"""Recordings that are damaged, hold a still picture, or come from a share with trouble."""

import io
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from runback import features
from runback.activity.service import APP
from runback.core import clock
from runback.demo import edge_cases_video as edge_cases
from runback.jobs.models import Job
from runback.jobs.periodic import enqueue_periodic_jobs
from runback.jobs.service import enqueue
from runback.media import processing, service
from runback.media.contracts import FrameImage, MediaToolError, PreviewPlan, ToolErrorCode
from runback.media.ffmpeg import FFmpegTools
from runback.media.jobs import CLEAN_JOB, RETRY_JOB, CleanPayload, RetryPayload
from runback.media.models import DerivedAsset
from runback.media.pictures import sheet_key
from runback.media.process import ToolRun
from runback.media.ranges import Span
from runback.sources.local import LocalFileSource
from tests.media.conftest import RUN_2, make_recording, overwrite


def job_of(db: Session, content_id: UUID, kind: str) -> Job:
    db.expire_all()

    return db.scalars(select(Job).where(Job.target_id == str(content_id), Job.kind == kind)).one()


def default_version(client: TestClient, content_id: UUID) -> dict[str, Any]:
    versions = client.get(f"/api/media/{content_id}").json()["playback"]["versions"]

    return dict(versions[0])


def make_version(client: TestClient, content_id: UUID, run_jobs) -> dict[str, Any]:
    client.post(f"/api/media/{content_id}/previews", json={})
    run_jobs()

    return default_version(client, content_id)


# ---------------------------------------------------------------- the picture on screen


@pytest.mark.parametrize("name", ["still.mp4", "still.mkv"])
def test_a_picture_that_is_held_for_long_is_found(
    db: Session, add_video, run_jobs, stores: Path, tmp_path: Path, name: str
):
    content_id = add_video(make_recording(tmp_path, name, 40, held="between(t,5.01,35)"))
    run_jobs()
    video = service.open_video(db, content_id)

    frame = service.extract_frame(video, 30_000, tmp_path / "frame.png", scratch_dir=stores / "scratch")

    assert frame.at_ms == pytest.approx(5000, abs=100)


@pytest.mark.parametrize("name", ["damaged.mp4", "damaged.mkv"])
def test_a_picture_from_after_unverified_damage_is_not_used(
    db: Session, add_video, run_jobs, stores: Path, tmp_path: Path, name: str
):
    recording = make_recording(tmp_path, name, 60)
    overwrite(recording, 0.2, 0.6)
    content_id = add_video(recording)
    run_jobs()
    video = service.open_video(db, content_id)
    assert [span.state for span in video.spans] == ["readable", "unverified", "readable"]

    with pytest.raises(MediaToolError) as failure:
        service.extract_frame(video, 38_000, tmp_path / "frame.png", scratch_dir=stores / "scratch")

    assert failure.value.code == "no_frame"


# The length of an MP4 is that of its picture, which ends here before the sound does.
@pytest.mark.parametrize(("name", "fewest_places"), [("still.mp4", 16), ("still.mkv", 20)])
def test_a_still_is_no_damage_in_a_seek_sheet(
    db: Session, add_video, run_jobs, tmp_path: Path, name: str, fewest_places: int
):
    """One place per second. The picture stands still from 5 s to 12 s, and from 15 s to the end."""
    held = "between(t,5.01,12)+gte(t,15.01)"
    content_id = add_video(make_recording(tmp_path, name, 20, held=held))
    run_jobs()

    [sheet] = service.get_assets(db, content_id, "seek_sheet")
    frames = (sheet.detail or {})["frames"]

    assert len(frames) >= fewest_places
    assert None not in frames
    assert frames[6:11] == pytest.approx([5000] * 5, abs=100)
    assert frames[16:] == pytest.approx([15_000] * len(frames[16:]), abs=100)


def test_a_seek_sheet_hides_a_held_picture_where_damage_is_found_later(
    db: Session, signed_in_client: TestClient, add_video, run_jobs, tmp_path: Path
):
    content_id = add_video(make_recording(tmp_path, "still.mkv", 20, held="between(t,5.01,12)"))
    run_jobs()
    ranges = [
        Span(0, 8000, "readable", "x"),
        Span(8000, 9000, "failed", "x"),
        Span(9000, 20_000, "readable", "x"),
    ]
    service.replace_spans(db, content_id, ranges)
    db.commit()

    [sheet] = signed_in_client.get(f"/api/media/{content_id}/seek-sheets").json()["sheets"]

    assert [index for index, at_ms in enumerate(sheet["frames"]) if at_ms is None] == [8]


def test_a_place_that_took_too_long_is_not_called_damaged(
    db: Session, add_video, run_jobs, tmp_path: Path, monkeypatch
):
    find_held_picture = service.extract_frame

    def hang(*_arguments: object, **_options: object) -> None:
        raise MediaToolError("tool_timeout", "Too slow.")

    content_id = add_video(make_recording(tmp_path, "still.mkv", 20, held="between(t,5.01,12)"))
    monkeypatch.setattr(service, "extract_frame", hang)
    run_jobs()

    job = job_of(db, content_id, service.PICTURES_JOB)
    assert (job.state, job.error_code) == ("queued", "tool_timeout")
    assert [sheet.state for sheet in service.get_assets(db, content_id, "seek_sheet")] == ["pending"]

    monkeypatch.setattr(service, "extract_frame", find_held_picture)
    job.run_after = None
    db.commit()
    run_jobs()

    [sheet] = service.get_assets(db, content_id, "seek_sheet")
    assert None not in (sheet.detail or {})["frames"]


def test_a_place_that_takes_too_long_does_not_stop_the_other_sheets(
    db: Session, add_video, run_jobs, tmp_path: Path, monkeypatch
):
    """Every way to find the picture of one place hangs, on the first of two sheets."""
    extract = FFmpegTools.extract_frame
    find_held_picture = service.extract_frame
    places: list[float] = []

    def hang_at_5_s(tools: FFmpegTools, video, at_ms: float, *arguments, **options) -> FrameImage:
        places.append(at_ms)

        if at_ms == 5000:
            raise MediaToolError("tool_timeout", "Too slow.")

        return extract(tools, video, at_ms, *arguments, **options)

    def hang_after_5_s(*arguments, **options) -> FrameImage:
        if places[-1] == 5000:
            raise MediaToolError("tool_timeout", "Too slow.")

        return find_held_picture(*arguments, **options)

    monkeypatch.setattr(FFmpegTools, "extract_frame", hang_at_5_s)
    monkeypatch.setattr(service, "extract_frame", hang_after_5_s)
    content_id = add_video(make_recording(tmp_path, "clip.mkv", 120))
    run_jobs()

    assert places.count(5000) == 1
    job = job_of(db, content_id, service.PICTURES_JOB)
    assert (job.state, job.error_code) == ("queued", "tool_timeout")
    states = {sheet.config_key: sheet.state for sheet in service.get_assets(db, content_id, "seek_sheet")}
    assert states == {sheet_key(0): "pending", sheet_key(1): "ready"}


# ---------------------------------------------------------------- a share with trouble


@pytest.fixture
def clip_with_failing_reads(add_video, run_jobs, tmp_path: Path, monkeypatch):
    """A clip of 40 s of which the next decodes end at these moments, without a word."""

    def make(*endings_ms: int) -> UUID:
        content_id: UUID = add_video(make_recording(tmp_path, "clip.mkv", 40))
        run_jobs()
        decode = FFmpegTools.decode
        endings = list(endings_ms)

        def stop_early(tools: FFmpegTools, video, start_ms: int, end_ms: int):
            return decode(tools, video, start_ms, endings.pop(0) if endings else end_ms)

        monkeypatch.setattr(FFmpegTools, "decode", stop_early)

        return content_id

    return make


@pytest.mark.parametrize("ending_ms", [29_000, 28_500])
def test_a_failed_read_does_not_give_an_older_picture(
    db: Session, clip_with_failing_reads, stores: Path, tmp_path: Path, ending_ms: int
):
    video = service.open_video(db, clip_with_failing_reads(ending_ms))

    frame = service.extract_frame(video, 30_000, tmp_path / "frame.png", scratch_dir=stores / "scratch")

    assert frame.at_ms == pytest.approx(30_000, abs=2)


def test_a_picture_is_not_saved_while_reads_keep_failing(
    db: Session, signed_in_client: TestClient, clip_with_failing_reads, run_jobs
):
    content_id = clip_with_failing_reads(29_000, 29_500)
    frame = signed_in_client.post(f"/api/media/{content_id}/frames", json={"at_ms": 30_000}).json()
    run_jobs()

    job = job_of(db, content_id, service.SAVE_FRAME_JOB)
    assert (job.state, job.error_code) == ("queued", "source_unreadable")
    assert signed_in_client.get(f"/api/media/frames/{frame['id']}").json()["state"] == "waiting"


@pytest.mark.parametrize(("failures", "is_found"), [(1, True), (2, False)])
def test_a_picture_that_was_found_is_extracted_once_more(
    db: Session, add_video, run_jobs, stores: Path, tmp_path: Path, monkeypatch, failures: int, is_found: bool
):
    """The same empty result twice, from a file that can be read, is about the file."""
    extract = FFmpegTools.extract_frame
    left = [None] * failures
    direct_reads: list[tuple[int, int]] = []

    def stop_early(tools: FFmpegTools, *arguments, **options):
        if left:
            left.pop()
            raise MediaToolError("no_frame", "Nothing.")

        return extract(tools, *arguments, **options)

    content_id = add_video(make_recording(tmp_path, "clip.mkv", 40))
    run_jobs()
    video = service.open_video(db, content_id)
    monkeypatch.setattr(FFmpegTools, "extract_frame", stop_early)

    def extract_at_30_s() -> FrameImage:
        return service.extract_frame(
            video,
            30_000,
            tmp_path / "frame.png",
            scratch_dir=stores / "scratch",
            read_bytes=lambda start, end: direct_reads.append((start, end)),
        )

    if is_found:
        assert extract_at_30_s().at_ms == pytest.approx(30_000, abs=2)
    else:
        with pytest.raises(MediaToolError, match="Nothing"):
            extract_at_30_s()

    assert len(direct_reads) == 1


def test_a_read_error_that_the_tools_keep_quiet_about_is_no_damage(
    db: Session, add_video, run_jobs, monkeypatch
):
    class FailingFile(io.BytesIO):
        def read(self, size: int | None = -1, /) -> bytes:
            raise OSError(5, "Input/output error")

    decode = FFmpegTools.decode

    def stop_halfway(tools: FFmpegTools, video, start_ms: int, end_ms: int):
        return decode(tools, video, start_ms, (start_ms + end_ms) // 2)

    content_id = add_video(RUN_2)
    monkeypatch.setattr(FFmpegTools, "decode", stop_halfway)
    monkeypatch.setattr(LocalFileSource, "open", lambda _source, _path: FailingFile())
    run_jobs()

    job = job_of(db, content_id, service.CHECK_JOB)
    assert (job.state, job.error_code) == ("queued", "source_unreadable")
    assert service.get_probe(db, content_id).state == "pending"
    assert service.get_spans(db, content_id) == []


def queue_retry(db: Session) -> None:
    """What the app does by itself every few hours. A scan does not announce an unchanged file again."""
    enqueue(db, RETRY_JOB, RetryPayload(), dedupe_key="checks", requested_by=APP)
    db.commit()


def test_a_check_that_gave_up_on_an_unreadable_file_starts_again_when_its_source_is_back(
    db: Session, add_video, run_jobs, library_source, monkeypatch
):
    def fail_to_read(_tools: FFmpegTools, _path: Path) -> None:
        raise MediaToolError("source_unreadable", "Not readable.")

    source, _ = library_source
    content_id = add_video(RUN_2)

    with monkeypatch.context() as patch:
        patch.setattr(FFmpegTools, "probe", fail_to_read)

        for _attempt in range(3):
            job_of(db, content_id, service.CHECK_JOB).run_after = func.now()
            db.commit()
            run_jobs()

    assert job_of(db, content_id, service.CHECK_JOB).state == "failed"

    source.health = "offline"
    db.commit()
    queue_retry(db)
    run_jobs()
    assert job_of(db, content_id, service.CHECK_JOB).state == "failed"

    source.health = "healthy"
    db.commit()
    queue_retry(db)
    run_jobs()

    db.expire_all()
    assert service.get_probe(db, content_id).state == "ok"
    assert service.list_stuck_checks(db) == []


@pytest.fixture
def slow_video(db: Session, add_video, run_jobs, monkeypatch) -> UUID:
    """The share stalled during every attempt to check it, and works again now."""

    def stall(_tools: FFmpegTools, _path: Path) -> None:
        raise MediaToolError("tool_timeout", "Too slow.")

    content_id: UUID = add_video(RUN_2)

    with monkeypatch.context() as patch:
        patch.setattr(FFmpegTools, "probe", stall)

        for _attempt in range(3):
            assert service.get_probe(db, content_id).state == "pending"
            job_of(db, content_id, service.CHECK_JOB).run_after = func.now()
            db.commit()
            run_jobs()
            db.expire_all()

    return content_id


def test_a_check_that_took_too_long_is_not_an_unreadable_file(
    db: Session, run_jobs, signed_in_client: TestClient, slow_video: UUID
):
    assert [problem.kind for problem in service.list_problems(db)] == ["not_checked"]
    refused = signed_in_client.post(f"/api/media/{slow_video}/frames", json={"at_ms": 0})
    assert refused.json()["code"] == "video_check_too_slow"

    queue_retry(db)
    run_jobs()

    db.expire_all()
    assert service.get_probe(db, slow_video).state == "ok"
    assert service.list_problems(db) == []


def test_the_app_tries_a_slow_check_again_by_itself(db: Session, run_jobs, slow_video: UUID, monkeypatch):
    """Through the real schedule, as nothing else announces a file that did not change."""
    retries = [periodic for periodic in features.PERIODIC_JOBS if periodic.kind == RETRY_JOB]
    monkeypatch.setattr(features, "PERIODIC_JOBS", retries)

    enqueue_periodic_jobs()
    run_jobs()

    db.expire_all()
    assert service.get_probe(db, slow_video).state == "ok"


def test_the_owner_can_try_a_slow_check_again(
    db: Session, run_jobs, signed_in_client: TestClient, slow_video: UUID
):
    assert signed_in_client.post(f"/api/media/{slow_video}/full-check").status_code == 202
    run_jobs()

    db.expire_all()
    assert service.get_probe(db, slow_video).state == "ok"


# ---------------------------------------------------------------- versions for the browser


def test_a_recording_whose_sound_goes_on_after_the_picture_can_be_played(
    signed_in_client: TestClient, add_video, run_jobs, tmp_path: Path
):
    content_id = add_video(make_recording(tmp_path, "long-sound.mkv", 15, held="gte(t,12)"))
    run_jobs()

    version = make_version(signed_in_client, content_id, run_jobs)

    assert (version["state"], version["gaps"]) == ("ready", [])


@pytest.mark.parametrize(("seconds", "made_ms"), [(15, 6000), (15 * 60, 15 * 60_000 - 8000)])
def test_a_version_that_misses_footage_is_tried_again(
    db: Session,
    signed_in_client: TestClient,
    add_video,
    run_jobs,
    tmp_path: Path,
    monkeypatch,
    seconds: int,
    made_ms: int,
):
    """A failed read can end the tool early without a word. Of a long recording, that is less than 1%."""
    make_preview = FFmpegTools.make_preview

    def stop_early(tools: FFmpegTools, video, output, plan: PreviewPlan, **limits) -> None:
        make_preview(tools, video, output, PreviewPlan(None, 1, False, end_ms=made_ms), **limits)

    content_id = add_video(make_recording(tmp_path, "clip.mkv", seconds))
    run_jobs()

    with monkeypatch.context() as patch:
        patch.setattr(FFmpegTools, "make_preview", stop_early)
        assert make_version(signed_in_client, content_id, run_jobs)["state"] != "ready"

    job = job_of(db, content_id, service.PREVIEW_JOB)
    assert (job.state, job.error_code) == ("queued", "tool_failed")

    job.run_after = None
    db.commit()
    run_jobs()
    assert default_version(signed_in_client, content_id)["state"] == "ready"


@pytest.mark.parametrize(
    ("is_readable", "error_code", "asset_state"),
    [(True, "tool_failed", "failed"), (False, "source_unreadable", "pending")],
)
def test_a_version_that_is_always_too_short_blames_the_source_only_when_it_cannot_be_read(
    db: Session,
    signed_in_client: TestClient,
    add_video,
    run_jobs,
    tmp_path: Path,
    monkeypatch,
    is_readable: bool,
    error_code: str,
    asset_state: str,
):
    make_preview = FFmpegTools.make_preview

    def stop_early(tools: FFmpegTools, video, output, plan: PreviewPlan, **limits) -> None:
        make_preview(tools, video, output, PreviewPlan(None, 1, False, end_ms=6000), **limits)

    def fail_to_read(*_arguments: object) -> int:
        raise MediaToolError("source_unreadable", "Gone.")

    content_id = add_video(make_recording(tmp_path, "clip.mkv", 15))
    run_jobs()
    monkeypatch.setattr(FFmpegTools, "make_preview", stop_early)

    if not is_readable:
        monkeypatch.setattr(processing, "read_directly", fail_to_read)

    make_version(signed_in_client, content_id, run_jobs)

    while (job := job_of(db, content_id, service.PREVIEW_JOB)).state == "queued":
        job.run_after = None
        db.commit()
        run_jobs()

    [asset] = service.get_assets(db, content_id, "preview")
    assert (job.state, job.attempts, job.error_code) == ("failed", job.max_attempts, error_code)
    assert asset.state == asset_state
    assert ("offline" in (job.error_detail or "")) is not is_readable


@pytest.mark.parametrize(
    ("damage", "gap"), [((0, 1000), (0, 1000)), ((5000, 6000), (5000, 6000)), ((6500, 7000), (6500, 8000))]
)
def test_footage_after_damage_stays_in_the_version(
    db: Session,
    signed_in_client: TestClient,
    add_video,
    run_jobs,
    edge_library: Path,
    damage: tuple[int, int],
    gap: tuple[int, int],
):
    """The clip has a key picture every 2 s, where an unchanged picture can come back."""
    start_ms, end_ms = damage
    content_id = add_video(edge_library / edge_cases.WITH_CHAPTERS_MATROSKA)
    run_jobs()
    ranges = [
        Span(0, start_ms, "readable", "full_check"),
        Span(start_ms, end_ms, "failed", "full_check"),
        Span(end_ms, 12_000, "readable", "full_check"),
    ]
    service.replace_spans(db, content_id, [span for span in ranges if span.length_ms])
    db.commit()

    version = make_version(signed_in_client, content_id, run_jobs)

    assert (version["state"], version["covers_until_ms"]) == ("ready", None)
    [found] = version["gaps"]
    assert found["start_ms"] == gap[0]
    assert gap[1] <= found["end_ms"] <= gap[1] + 2000


def test_a_version_never_takes_the_last_free_space(
    db: Session, signed_in_client: TestClient, add_video, run_jobs, edge_library: Path, monkeypatch
):
    content_id = add_video(edge_library / edge_cases.IN_HEVC)
    run_jobs()

    limits: list[int] = []

    def grow(_tools: FFmpegTools, _video, _output, _plan, *, max_output_bytes: int, **_limits) -> None:
        limits.append(max_output_bytes)
        raise MediaToolError("output_too_large", "Too large.")

    monkeypatch.setattr(FFmpegTools, "make_preview", grow)
    monkeypatch.setattr("runback.media.store.free_bytes", lambda _root: 5_000_000)
    make_version(signed_in_client, content_id, run_jobs)

    job = job_of(db, content_id, service.PREVIEW_JOB)
    assert limits == [5_000_000]
    assert (job.state, job.error_code) == ("queued", "no_space")


@pytest.fixture
def outdated_version(
    db: Session, signed_in_client: TestClient, add_video, run_jobs, edge_library: Path
) -> tuple[UUID, dict[str, Any]]:
    """Made while the middle was not checked. After that, a full check finds damage there."""
    recording = edge_library / edge_cases.WITH_CHAPTERS_MATROSKA
    content_id = add_video(recording)
    run_jobs()
    version = make_version(signed_in_client, content_id, run_jobs)
    assert (version["state"], version["gaps"], version["is_outdated"]) == ("ready", [], False)

    decode = FFmpegTools.decode

    def with_damage(tools: FFmpegTools, video, start_ms: int, end_ms: int):
        part = decode(tools, video, start_ms, end_ms)

        if video.path.suffix != ".mkv":
            return part

        def is_good(frame) -> bool:
            return not 5000 <= frame.start_ms < 6000

        return replace(
            part,
            video=tuple(filter(is_good, part.video)),
            audio=tuple(filter(is_good, part.audio)),
            reported_errors=True,
        )

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(FFmpegTools, "decode", with_damage)
        signed_in_client.post(f"/api/media/{content_id}/full-check")
        run_jobs()

    db.expire_all()
    assert any(span.state == "failed" for span in service.get_spans(db, content_id))

    return content_id, version


def file_of(client: TestClient, version: dict[str, Any]) -> bytes:
    answer = client.get(f"/api/media/previews/{version['preview_id']}/file")
    assert answer.status_code == 200

    return bytes(answer.content)


def test_a_version_is_made_again_when_a_check_finds_damage_later(
    signed_in_client: TestClient, run_jobs, outdated_version: tuple[UUID, dict[str, Any]]
):
    content_id, _ = outdated_version
    before = default_version(signed_in_client, content_id)
    assert (before["state"], before["is_outdated"]) == ("ready", True)
    old_file = file_of(signed_in_client, before)

    requested = signed_in_client.post(f"/api/media/{content_id}/previews", json={}).json()
    again = signed_in_client.post(f"/api/media/{content_id}/previews", json={}).json()
    assert requested == again
    assert requested["job_id"] != before["job_id"]
    assert (requested["state"], requested["is_outdated"]) == ("ready", True)
    # The old one plays until the new one is there.
    assert file_of(signed_in_client, requested) == old_file

    run_jobs()

    after = default_version(signed_in_client, content_id)
    assert (after["state"], after["is_outdated"]) == ("ready", False)
    assert after["gaps"][0]["start_ms"] == 5000
    assert file_of(signed_in_client, after) != old_file


def add_second_preview(db: Session, stores: Path, content_id: UUID, *, is_chosen: bool) -> DerivedAsset:
    """Beside the one that is there, with the same key. Its file is named by that key, as all were before."""
    db.expire_all()
    [first] = service.get_assets(db, content_id, "preview")
    first.is_chosen = not is_chosen
    db.flush()
    second = DerivedAsset(
        content_id=content_id,
        kind="preview",
        config_key=first.config_key,
        number=2,
        is_chosen=is_chosen,
        state="ready",
        store="derived",
        relative_path=f"media/{content_id}/preview/{first.config_key}-{uuid4()}.mp4",
        mime_type="video/mp4",
        size_bytes=6,
        detail=first.detail,
    )
    db.add(second)
    db.commit()
    (stores / "derived" / str(second.relative_path)).write_bytes(b"second")

    return second


@pytest.mark.parametrize("fails", [False, True])
def test_two_previews_side_by_side_survive_all_work(
    db: Session,
    signed_in_client: TestClient,
    run_jobs,
    stores: Path,
    outdated_version: tuple[UUID, dict[str, Any]],
    monkeypatch,
    fails: bool,
):
    content_id, version = outdated_version
    second = add_second_preview(db, stores, content_id, is_chosen=False)
    second_file = service.asset_file(second)
    assert second_file is not None

    if fails:

        def fail(*_arguments: object, **_options: object) -> None:
            raise MediaToolError("tool_failed", "Broken.")

        monkeypatch.setattr(FFmpegTools, "make_preview", fail)

    # Makes the chosen one again. Then everything else that works on this video or on the stores.
    after = make_version(signed_in_client, content_id, run_jobs)
    assert (after["preview_id"], after["is_outdated"]) == (version["preview_id"], fails)

    # The same job once more: "already done", which cleans up after itself again.
    enqueue(
        db,
        service.PREVIEW_JOB,
        service.AssetPayload(asset_id=UUID(version["preview_id"])),
        dedupe_key="once more",
        requested_by=APP,
    )
    enqueue(
        db,
        service.PICTURES_JOB,
        service.ContentPayload(content_id=content_id),
        dedupe_key="once more",
        requested_by=APP,
    )
    enqueue(db, CLEAN_JOB, CleanPayload(), dedupe_key="cache", requested_by=APP)
    enqueue(db, RETRY_JOB, RetryPayload(), dedupe_key="retry", requested_by=APP)
    db.commit()
    signed_in_client.post(f"/api/media/{content_id}/full-check")
    run_jobs()

    db.expire_all()
    first, second = service.get_assets(db, content_id, "preview")
    assert [(item.number, item.is_chosen, item.state) for item in (first, second)] == [
        (1, True, "ready"),
        (2, False, "ready"),
    ]
    assert second_file.read_bytes() == b"second"
    # No preview is removed by itself, so the file that was replaced is still there.
    folder = second_file.parent
    names = {item.name for item in folder.iterdir()}
    assert names >= {Path(str(item.relative_path)).name for item in (first, second)}
    assert len(names) == (2 if fails else 3)


def test_work_on_a_preview_goes_by_its_id(
    db: Session,
    signed_in_client: TestClient,
    run_jobs,
    stores: Path,
    outdated_version: tuple[UUID, dict[str, Any]],
):
    """The second one is chosen, plays, and is made again. The first is not touched."""
    content_id, version = outdated_version
    old_file = file_of(signed_in_client, version)
    second_id = add_second_preview(db, stores, content_id, is_chosen=True).id
    assert default_version(signed_in_client, content_id)["preview_id"] == str(second_id)

    after = make_version(signed_in_client, content_id, run_jobs)

    assert (after["preview_id"], after["is_outdated"]) == (str(second_id), False)
    assert file_of(signed_in_client, after) != b"second"
    assert file_of(signed_in_client, version) == old_file
    db.expire_all()
    first, second = service.get_assets(db, content_id, "preview")
    assert first.made_at is not None and second.made_at is not None
    assert first.made_at < second.made_at


def test_an_outdated_version_stays_when_making_it_again_fails(
    db: Session,
    signed_in_client: TestClient,
    run_jobs,
    outdated_version: tuple[UUID, dict[str, Any]],
    monkeypatch,
):
    def fail(*_arguments: object, **_options: object) -> None:
        raise MediaToolError("tool_failed", "Broken.")

    content_id, _ = outdated_version
    monkeypatch.setattr(FFmpegTools, "make_preview", fail)

    version = make_version(signed_in_client, content_id, run_jobs)

    assert (version["state"], version["is_outdated"]) == ("ready", True)
    assert file_of(signed_in_client, version)
    assert db.get_one(Job, UUID(version["job_id"])).state == "failed"


# ---------------------------------------------------------------- a probe that hit a failed read


@pytest.mark.parametrize("code", ["not_a_video", "no_video_stream"])
def test_a_probe_that_fails_once_is_no_answer_about_the_video(
    db: Session, add_video, run_jobs, monkeypatch, code: ToolErrorCode
):
    # FFmpeg keeps a failed read to itself and only says that it found no video.
    probe = FFmpegTools.probe
    failures = [MediaToolError(code, "No video.")]

    def fail_once(tools: FFmpegTools, path: Path):
        if failures:
            raise failures.pop()

        return probe(tools, path)

    monkeypatch.setattr(FFmpegTools, "probe", fail_once)
    content_id = add_video(RUN_2)
    run_jobs()

    db.expire_all()
    assert service.get_probe(db, content_id).state == "pending"

    job_of(db, content_id, service.CHECK_JOB).run_after = func.now()
    db.commit()
    run_jobs()

    db.expire_all()
    assert service.get_probe(db, content_id).state == "ok"


def test_a_file_that_cannot_be_read_directly_is_not_called_no_video(
    db: Session, add_video, run_jobs, monkeypatch
):
    def find_no_video(_tools: FFmpegTools, _path: Path) -> None:
        raise MediaToolError("not_a_video", "No video.")

    def fail_to_read(*_arguments: object) -> int:
        raise MediaToolError("source_unreadable", "Not readable.")

    monkeypatch.setattr(FFmpegTools, "probe", find_no_video)
    monkeypatch.setattr(processing, "read_directly", fail_to_read)
    content_id = add_video(RUN_2)
    run_jobs()

    db.expire_all()
    assert service.get_probe(db, content_id).state == "pending"


@pytest.mark.parametrize(("exit_code", "messages"), [(-9, ""), (1, "Cannot allocate memory")])
def test_a_probe_that_was_ended_does_not_judge_the_file(
    tools: FFmpegTools, monkeypatch, exit_code: int, messages: str
):
    ended = ToolRun(exit_code=exit_code, output="", messages=messages, bytes_read=0)
    monkeypatch.setattr(FFmpegTools, "_ffprobe", lambda *_arguments, **_options: ended)

    with pytest.raises(MediaToolError) as failure:
        tools.probe(RUN_2)

    assert failure.value.code == "tool_stopped"


def check_jobs(db: Session) -> list[Job]:
    db.expire_all()

    return list(db.scalars(select(Job).where(Job.kind == service.CHECK_JOB)))


def run_every_try(db: Session, run_jobs) -> None:
    for _attempt in range(3):
        db.execute(update(Job).where(Job.state == "queued").values(run_after=None))
        db.commit()
        run_jobs()


@pytest.mark.parametrize(
    ("ends_can_be_read", "state", "error_code"), [(True, "failed", "tool_failed"), (False, "pending", None)]
)
def test_a_file_that_always_stops_the_probe_gets_an_answer(
    db: Session, add_video, run_jobs, monkeypatch, ends_can_be_read: bool, state: str, error_code: str | None
):
    ended = ToolRun(exit_code=1, output="", messages="Cannot allocate memory", bytes_read=0)
    monkeypatch.setattr(FFmpegTools, "_ffprobe", lambda *_arguments, **_options: ended)

    if not ends_can_be_read:

        def fail_to_read(*_arguments: object) -> int:
            raise MediaToolError("source_unreadable", "Not readable.")

        monkeypatch.setattr(processing, "read_directly", fail_to_read)

    content_id = add_video(RUN_2)
    run_every_try(db, run_jobs)

    probe = service.get_probe(db, content_id)
    assert (probe.state, probe.error_code) == (state, error_code)
    assert service.list_stuck_checks(db) == ([] if ends_can_be_read else [content_id])


def test_a_file_that_stays_unreadable_is_tried_less_and_less_often(
    db: Session, add_video, run_jobs, monkeypatch
):
    def fail_to_read(_tools: FFmpegTools, _path: Path) -> None:
        raise MediaToolError("source_unreadable", "Not readable.")

    monkeypatch.setattr(FFmpegTools, "probe", fail_to_read)
    add_video(RUN_2)
    run_every_try(db, run_jobs)

    for _round in range(2):
        queue_retry(db)
        run_every_try(db, run_jobs)

    # The first new try comes with the next round; after that rounds are left out.
    assert len(check_jobs(db)) == 2

    db.execute(update(Job).values(finished_at=clock.now() - timedelta(days=8)))
    db.commit()
    queue_retry(db)
    run_jobs()
    assert len(check_jobs(db)) == 3
