"""The background work from a new file to its ranges and pictures."""

import os
from pathlib import Path
from uuid import UUID

import pytest
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.activity.service import APP
from runback.core.ids import new_id
from runback.demo import edge_cases_video as edge_cases
from runback.jobs.models import Job
from runback.jobs.service import enqueue
from runback.media import service, store
from runback.media.contracts import MediaToolError
from runback.media.ffmpeg import FFmpegTools
from runback.media.jobs import CLEAN_JOB, CleanPayload
from runback.media.models import DerivedAsset, SavedFrame
from runback.sources.models import Content, Entry
from runback.sources.service import announce_content_ready
from tests.media.conftest import RECOVERED_MKV, RUN_2, RUN_4_DAMAGED


def jobs_of(db: Session, content_id: UUID) -> dict[str, Job]:
    db.expire_all()
    rows = db.scalars(select(Job).where(Job.target_id == str(content_id)).order_by(Job.created_at))

    return {job.kind: job for job in rows}


def bytes_read(job: Job) -> int:
    return sum(stage["bytes_read"] for stage in (job.result or {})["stages"])


def ranges_of(db: Session, content_id: UUID) -> list[tuple[int, int, str]]:
    return [(span.start_ms, span.end_ms, span.state) for span in service.get_spans(db, content_id)]


def sheets_of(db: Session, content_id: UUID) -> list[DerivedAsset]:
    return service.get_assets(db, content_id, "seek_sheet")


def announce_again(db: Session, content_id: UUID) -> None:
    content = db.get_one(Content, content_id)
    announce_content_ready(db, content, db.scalars(select(Entry).where(Entry.content_id == content_id)).one())
    db.commit()


# ---------------------------------------------------------------- what happens by itself


def test_a_new_video_is_checked_at_both_ends_only(db: Session, add_video, run_jobs):
    content_id = add_video(RUN_2)
    run_jobs()

    probe = service.get_probe(db, content_id)
    assert (probe.state, probe.duration_ms, probe.duration_source) == ("ok", 32_000, "video_stream")
    assert ranges_of(db, content_id) == [
        (0, 3000, "readable"),
        (3000, 29_000, "unverified"),
        (29_000, 32_000, "readable"),
    ]

    jobs = jobs_of(db, content_id)
    assert set(jobs) == {service.CHECK_JOB, service.PICTURES_JOB}
    assert all(job.source_id is not None and job.target_type == "content" for job in jobs.values())
    assert [stage["stage"] for stage in (jobs[service.CHECK_JOB].result or {})["stages"]] == [
        "probe",
        "start_check",
        "end_check",
    ]


def test_a_full_check_on_request_reads_everything(db: Session, add_video, run_jobs):
    content_id = add_video(RUN_2)
    run_jobs()

    service.request_full_check(db, content_id)
    db.commit()
    run_jobs()

    assert ranges_of(db, content_id) == [(0, 32_000, "readable")]
    assert bytes_read(jobs_of(db, content_id)[service.FULL_CHECK_JOB]) >= RUN_2.stat().st_size


def test_little_of_a_long_recording_is_read_by_itself(db: Session, add_video, run_jobs, edge_library: Path):
    recording = edge_library / edge_cases.LONG_RECORDING
    content_id = add_video(recording, "long.mp4")
    run_jobs()

    jobs = jobs_of(db, content_id)
    assert service.FULL_CHECK_JOB not in jobs
    assert 0 < bytes_read(jobs[service.CHECK_JOB]) < recording.stat().st_size / 2
    assert service.get_facts(db, [content_id])[content_id].readable_until_ms is None

    # Pictures far apart come from the nearest one that is cheap to read, with its real time.
    frames = [at_ms for sheet in sheets_of(db, content_id) for at_ms in (sheet.detail or {})["frames"]]
    assert len(frames) > 200
    assert None not in frames
    assert frames == sorted(frames)


def test_a_failed_ending_starts_the_full_check(db: Session, add_video, run_jobs):
    content_id = add_video(RUN_4_DAMAGED)
    run_jobs()

    probe = service.get_probe(db, content_id)
    # The declared length is kept, but not believed.
    assert (probe.state, probe.duration_ms) == ("partial", 12_000)

    ranges = ranges_of(db, content_id)
    assert ranges[0][0] == 0
    assert ranges[0][2] == "readable"
    assert 5000 <= ranges[0][1] <= 8000
    assert ranges[-1] == (ranges[-1][0], 12_000, "failed")
    assert not any(state == "readable" for _, _, state in ranges[1:])

    facts = service.get_facts(db, [content_id])[content_id]
    assert facts.playable_ms == facts.readable_until_ms == ranges[-1][0]
    assert [problem.kind for problem in service.list_problems(db)] == ["damaged"]


def test_no_picture_is_claimed_for_a_damaged_part(db: Session, add_video, run_jobs):
    content_id = add_video(RUN_4_DAMAGED)
    run_jobs()

    frames = [at_ms for sheet in sheets_of(db, content_id) for at_ms in (sheet.detail or {})["frames"]]
    damaged_from = service.get_facts(db, [content_id])[content_id].readable_until_ms

    assert len(frames) == 12
    assert frames[-1] is None
    assert all(at_ms < damaged_from for at_ms in frames if at_ms is not None)


def test_the_stored_ranges_do_not_depend_on_the_run(db: Session, add_video, run_jobs):
    content_id = add_video(RUN_4_DAMAGED)
    run_jobs()
    first = ranges_of(db, content_id)

    for _ in range(2):
        service.request_full_check(db, content_id)
        db.commit()
        run_jobs()
        assert ranges_of(db, content_id) == first


def test_an_interrupted_recording_is_not_good_to_its_declared_end(
    db: Session, add_video, run_jobs, edge_library: Path
):
    content_id = add_video(edge_library / edge_cases.INTERRUPTED_RECORDING)
    run_jobs()

    probe = service.get_probe(db, content_id)
    readable = [end for _, end, state in ranges_of(db, content_id) if state == "readable"]

    if probe.duration_ms is None:
        assert max(readable) < 12_000
    else:
        assert probe.state == "partial"
        assert max(readable) < probe.duration_ms


@pytest.mark.parametrize(
    "path", [edge_cases.DISGUISED_PLAYLIST, edge_cases.DISGUISED_WEB_PAGE, edge_cases.EMPTY_FILE]
)
def test_what_is_no_video_is_listed_as_unreadable(
    db: Session, add_video, run_jobs, edge_library: Path, path: str
):
    broken_id = add_video(edge_library / path, "clip.mp4")
    good_id = add_video(RUN_2)
    run_jobs()

    probe = service.get_probe(db, broken_id)
    assert (probe.state, probe.error_code) == ("failed", "not_a_video")
    assert jobs_of(db, broken_id)[service.CHECK_JOB].state == "failed"
    assert [problem.kind for problem in service.list_problems(db)] == ["unreadable"]
    # The other files go on.
    assert service.get_probe(db, good_id).state == "ok"


# ---------------------------------------------------------------- pictures


def test_pictures_lie_outside_the_sources_and_show_their_time(
    db: Session, add_video, run_jobs, stores: Path, tools: FFmpegTools, tmp_path: Path
):
    before = {path: path.stat().st_mtime_ns for path in (stores / "sources").rglob("*")}
    content_id = add_video(RUN_2)
    added = {path: path.stat().st_mtime_ns for path in (stores / "sources").rglob("*")}
    run_jobs()

    assert before.keys() <= added.keys()
    assert {path: path.stat().st_mtime_ns for path in (stores / "sources").rglob("*")} == added

    [sheet] = sheets_of(db, content_id)
    detail = sheet.detail or {}
    file = service.asset_file(sheet)
    assert file is not None
    assert file.is_relative_to(stores / "derived")
    assert detail["frames"] == [second * 1000 for second in range(32)]

    with Image.open(file) as image:
        assert image.size == (sheet.width, sheet.height) == (1920, 4 * 108)

    [thumbnail] = service.get_assets(db, content_id, "thumbnail")
    assert (thumbnail.width, thumbnail.height) == (480, 270)


def test_a_second_scan_does_nothing_again(db: Session, add_video, run_jobs):
    content_id = add_video(RUN_2)
    run_jobs()
    paths = {asset.relative_path for asset in db.scalars(select(DerivedAsset))}

    before = {kind: job.id for kind, job in jobs_of(db, content_id).items()}

    announce_again(db, content_id)
    run_jobs()

    # Other features may do their own work again, such as `games`.
    assert {kind: job.id for kind, job in jobs_of(db, content_id).items()} == before
    assert {asset.relative_path for asset in db.scalars(select(DerivedAsset))} == paths


def test_deleted_pictures_are_made_again(db: Session, add_video, run_jobs, stores: Path):
    content_id = add_video(RUN_2)
    run_jobs()

    for file in (stores / "derived").rglob("*.jpg"):
        file.unlink()

    announce_again(db, content_id)
    run_jobs()

    db.expire_all()
    assets = [*service.get_assets(db, content_id, "thumbnail"), *sheets_of(db, content_id)]
    assert len(assets) == 2
    assert all(service.asset_file(asset) is not None for asset in assets)
    assert len(list((stores / "derived").rglob("*.jpg"))) == 2


def test_a_full_store_leaves_no_half_picture(db: Session, add_video, run_jobs, stores: Path, monkeypatch):
    monkeypatch.setattr(store, "free_bytes", lambda _root: 0)
    content_id = add_video(RUN_2)
    run_jobs()

    job = jobs_of(db, content_id)[service.PICTURES_JOB]
    assert (job.state, job.error_code) == ("queued", "no_space")
    assert [path for path in (stores / "derived").rglob("*") if path.is_file()] == []


# ---------------------------------------------------------------- the source


def test_an_offline_source_is_no_damage(db: Session, add_video, run_jobs, library_source):
    source, _ = library_source
    content_id = add_video(RUN_2)
    source.health = "offline"
    db.commit()
    run_jobs()

    job = jobs_of(db, content_id)[service.CHECK_JOB]
    assert (job.state, job.error_code) == ("queued", "source_offline")
    assert service.get_probe(db, content_id).state == "pending"


def test_results_about_replaced_bytes_are_not_saved(
    db: Session, add_video, run_jobs, stores: Path, monkeypatch
):
    content_id = add_video(RUN_2)
    file = stores / "sources" / "Videos" / RUN_2.name
    probe = FFmpegTools.probe

    def replace_then_probe(tools: FFmpegTools, path: Path):
        os.utime(file, (1, 1))
        return probe(tools, path)

    monkeypatch.setattr(FFmpegTools, "probe", replace_then_probe)
    run_jobs()

    assert service.get_probe(db, content_id).state == "pending"
    assert jobs_of(db, content_id)[service.CHECK_JOB].error_code == "source_changed"


# ---------------------------------------------------------------- frames for other features


def test_a_frame_is_the_one_on_screen(db: Session, add_video, run_jobs, stores: Path, tmp_path: Path):
    content_id = add_video(RUN_2)
    run_jobs()
    video = service.open_video(db, content_id)

    # 15 pictures a second: the one of 9.000 s stays until 9.067 s.
    for asked_ms, shown_ms in ((9000, 9000), (9050, 9000), (9066, 9067), (9070, 9067), (32_000, 31_933)):
        frame = service.extract_frame(video, asked_ms, tmp_path / "frame.png", scratch_dir=stores / "scratch")

        assert frame.at_ms == shown_ms
        assert (frame.width, frame.height) == (480, 270)


def test_a_saved_picture_is_never_removed_by_making_it_again(
    db: Session, add_video, run_jobs, stores: Path
):
    content_id = add_video(RUN_2)
    run_jobs()
    frame = service.request_frame(db, content_id, 9000, keep=True)
    db.commit()
    run_jobs()
    # As after putting back a backup that was made while the picture was still waiting.
    db.refresh(frame)
    frame.state, frame.relative_path = "pending", None
    db.commit()

    service.request_frame(db, content_id, 9000, keep=True)
    db.commit()
    run_jobs()

    assert len(list((stores / "saved" / "frames" / str(content_id)).iterdir())) == 2


def test_only_older_versions_of_exactly_the_same_name_are_removed(tmp_path: Path):
    current, older = f"sheet-{new_id()}.jpg", f"sheet-{new_id()}.jpg"
    others = {f"sheet-old-{new_id()}.jpg", "sheet-notes.jpg", f"sheet-{new_id()}.png"}

    folder = tmp_path / "frames"
    folder.mkdir()

    for name in (current, older, *others):
        (folder / name).write_bytes(b"picture")

    store.remove_older_versions(folder, current)

    assert {item.name for item in folder.iterdir()} == {current, *others}


@pytest.mark.parametrize(("old_width_change", "files_left"), [(0, 1), (100, 2)])
def test_an_older_picture_goes_only_for_one_that_holds_as_much(
    db: Session, add_video, run_jobs, stores: Path, old_width_change: int, files_left: int
):
    content_id = add_video(RUN_2)
    run_jobs()
    [thumbnail] = service.get_assets(db, content_id, "thumbnail")
    assert thumbnail.width is not None
    thumbnail.state = "pending"
    thumbnail.width += old_width_change
    db.commit()

    enqueue(
        db,
        service.PICTURES_JOB,
        service.ContentPayload(content_id=content_id),
        dedupe_key="again",
        requested_by=APP,
    )
    db.commit()
    run_jobs()

    assert len(list((stores / "derived" / "media" / str(content_id) / "thumbnail").iterdir())) == files_left


def test_a_frame_before_the_first_picture_is_the_first_one(
    db: Session, add_video, run_jobs, stores: Path, tmp_path: Path
):
    content_id = add_video(RECOVERED_MKV)
    run_jobs()
    video = service.open_video(db, content_id)

    frame = service.extract_frame(video, 0, tmp_path / "frame.png", scratch_dir=stores / "scratch")

    assert frame.at_ms == 144


def test_a_damaged_moment_has_no_frame(db: Session, add_video, run_jobs, stores: Path, tmp_path: Path):
    content_id = add_video(RUN_4_DAMAGED)
    run_jobs()
    video = service.open_video(db, content_id)

    with pytest.raises(MediaToolError) as failure:
        service.extract_frame(video, 10_000, tmp_path / "frame.png", scratch_dir=stores / "scratch")

    assert failure.value.code == "no_frame"


# ---------------------------------------------------------------- cleaning up


def test_only_expired_downloads_are_removed(db: Session, add_video, run_jobs, stores: Path):
    content_id = add_video(RUN_2)
    run_jobs()
    service.request_frame(db, content_id, 1000, keep=True)
    service.request_frame(db, content_id, 2000, keep=False)
    db.commit()
    run_jobs()
    assert len(list((stores / "cache").rglob("*.png"))) == 1

    downloaded = db.scalars(select(SavedFrame).where(~SavedFrame.kept)).one()
    downloaded.expires_at = downloaded.created_at
    db.commit()

    enqueue(db, CLEAN_JOB, CleanPayload(), dedupe_key="cache", requested_by=APP)
    db.commit()
    run_jobs()

    assert list((stores / "cache").rglob("*.png")) == []
    assert len(list((stores / "saved").rglob("*.png"))) == 1
