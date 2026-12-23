"""Recordings that are damaged, hold a still picture, or come from a share with trouble."""

import io
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from runback.demo import edge_cases_video as edge_cases
from runback.jobs.models import Job
from runback.media import service
from runback.media.contracts import MediaToolError, PreviewPlan
from runback.media.ffmpeg import FFmpegTools
from runback.media.ranges import Span
from runback.sources.local import LocalFileSource
from runback.sources.models import Content, Entry
from runback.sources.service import announce_content_ready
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


# ---------------------------------------------------------------- a share with trouble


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

    content = db.get_one(Content, slow_video)
    entry = db.scalars(select(Entry).where(Entry.content_id == slow_video)).one()
    announce_content_ready(db, content, entry)
    db.commit()
    run_jobs()

    db.expire_all()
    assert service.get_probe(db, slow_video).state == "ok"
    assert service.list_problems(db) == []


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


def test_a_version_that_misses_footage_is_not_offered(
    signed_in_client: TestClient, add_video, run_jobs, tmp_path: Path, monkeypatch
):
    make_preview = FFmpegTools.make_preview

    def stop_early(tools: FFmpegTools, video, output, plan: PreviewPlan, **limits) -> None:
        make_preview(tools, video, output, PreviewPlan(None, 1, False, end_ms=6000), **limits)

    content_id = add_video(make_recording(tmp_path, "clip.mkv", 15))
    run_jobs()
    monkeypatch.setattr(FFmpegTools, "make_preview", stop_early)

    assert make_version(signed_in_client, content_id, run_jobs)["state"] == "failed"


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
