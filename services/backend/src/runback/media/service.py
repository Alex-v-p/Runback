"""What other features and the API may ask about videos.

For other features: `get_facts` (lengths and damage), `list_problems` (for the check-up list), and
`open_video` with `extract_frame` (single pictures, for comparing copies).
"""

from collections.abc import Collection, Iterable
from dataclasses import dataclass, replace
from datetime import timedelta
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import Text, and_, cast, delete, exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from runback.activity import service as activity
from runback.core import clock
from runback.core.config import get_settings
from runback.core.errors import AppError, Conflict, InvalidRequest, NotFound, Unavailable
from runback.core.ids import new_id
from runback.jobs import service as jobs
from runback.jobs.models import Job
from runback.media import pictures, playback, store
from runback.media.checking import PartChecker, ReadBytes, read_directly
from runback.media.contracts import (
    DecodedFrame,
    DecodedPart,
    FrameImage,
    MediaToolError,
    MediaTools,
    StopCheck,
    VideoFile,
)
from runback.media.ffmpeg import FFmpegTools
from runback.media.models import (
    AssetKind,
    AssetState,
    DerivedAsset,
    MediaProbe,
    ProbeState,
    ReadableRange,
    SavedFrame,
)
from runback.media.playback import Stream, Version
from runback.media.ranges import (
    Span,
    failures_to_leave_out,
    first_failure_ms,
    is_failed_at,
    typical_frame_ms,
)
from runback.sources.contracts import ContentHandle, ContentUnavailable, UnavailableReason
from runback.sources.models import Content, Entry
from runback.sources.service import open_content

CHECK_JOB = "media.check"
FULL_CHECK_JOB = "media.full_check"
PICTURES_JOB = "media.pictures"
PREVIEW_JOB = "media.preview"
SAVE_FRAME_JOB = "media.save_frame"

# Lower goes first. What the owner waits for comes before work that the app starts by itself.
OWNER_PRIORITY = 10
CHECK_PRIORITY = 100
PICTURES_PRIORITY = 120
FULL_CHECK_PRIORITY = 200

ACTIVITY_SOURCE = "media"

# A frame that was only downloaded is not kept for longer.
DOWNLOADED_FRAME_LIFETIME = timedelta(days=1)

# How far to look back for the picture on screen, and how much further each time that none is found.
LOOK_BACK_MS = 1500
LOOK_BACK_GROWTH = 4
# A player's clock and a frame's time are rounded differently.
ROUNDING_MS = 1

# The error of a check that took too long in every attempt.
# How often stuck checks are tried, and the longest a file that keeps failing is left alone.
STUCK_ROUND = timedelta(hours=6)
LONGEST_STUCK_PAUSE = timedelta(days=7)

SLOW_CHECK = "tool_timeout"

WorkState = Literal["not_made", "waiting", "running", "ready", "failed", "cancelled"]


class ContentPayload(BaseModel):
    content_id: UUID


class AssetPayload(BaseModel):
    asset_id: UUID


class FramePayload(BaseModel):
    frame_id: UUID


# ---------------------------------------------------------------- for other features


@dataclass(frozen=True)
class VideoFacts:
    state: ProbeState
    # As declared by the file; None when it does not say.
    duration_ms: int | None
    # Without the parts that are known to be damaged. Parts that were not checked count.
    playable_ms: int | None
    # Where the first known damage starts, None when there is none.
    readable_until_ms: int | None
    width: int | None
    height: int | None
    video_codec: str | None
    audio_track_count: int | None
    # As written by the program that made the file. Evidence at most: re-encoding changes it.
    embedded_creation_time: str | None


@dataclass(frozen=True)
class VideoProblem:
    content_id: UUID
    # `not_checked`: reading took too long every time, which says nothing about the file.
    kind: Literal["unreadable", "damaged", "not_checked"]
    detail: str
    duration_ms: int | None
    readable_until_ms: int | None


@dataclass(frozen=True)
class OpenVideo:
    handle: ContentHandle
    file: VideoFile
    duration_ms: int | None
    spans: tuple[Span, ...]


def on_content_ready(db: Session, content: Content, entry: Entry) -> None:
    """Called when a stable file has a content identity. Does nothing for a video that is done."""
    if content.media_kind != "video":
        return

    db.execute(insert(MediaProbe).values(content_id=content.id, state="pending").on_conflict_do_nothing())
    probe = db.get_one(MediaProbe, content.id, populate_existing=True)

    if probe.state == "pending":
        _enqueue_for_content(db, CHECK_JOB, content.id, entry.source_id, CHECK_PRIORITY)
    elif took_too_long(probe):
        _check_again(db, probe, entry.source_id)
    elif probe.state != "failed":
        refresh_pictures(db, probe, entry.source_id, try_failed_again=True)


def announce_video_checked(db: Session) -> None:
    """Lets other features use the length of a video that was just checked, in the caller's transaction."""
    # Imported here: features.py imports this package.
    from runback.features import VIDEO_CHECKED_LISTENERS

    for listener in VIDEO_CHECKED_LISTENERS:
        listener(db)


def list_stuck_checks(db: Session) -> list[UUID]:
    """Videos about which nothing is known, because their share was slow or away in every attempt.

    A check that the owner cancelled is left alone.
    """
    waits_for_failed_check = exists().where(
        Job.kind == CHECK_JOB, Job.dedupe_key == cast(MediaProbe.content_id, Text), Job.state == "failed"
    )
    has_other_check = exists().where(
        Job.kind == CHECK_JOB, Job.dedupe_key == cast(MediaProbe.content_id, Text), Job.state != "failed"
    )
    took_too_long_before = and_(MediaProbe.state == "failed", MediaProbe.error_code == SLOW_CHECK)
    never_finished = and_(MediaProbe.state == "pending", waits_for_failed_check, ~has_other_check)

    return list(
        db.scalars(
            select(MediaProbe.content_id)
            .where(or_(took_too_long_before, never_finished))
            .order_by(MediaProbe.content_id)
        )
    )


def retry_stuck_check(db: Session, content_id: UUID) -> bool:
    """Whether it was queued. Not while the file is away."""
    try:
        source_id = open_content(db, content_id).entry.source_id
    except ContentUnavailable:
        return False

    probe = db.get_one(MediaProbe, content_id, with_for_update=True, populate_existing=True)

    if probe.state != "pending" and not took_too_long(probe):
        return False

    if _is_in_pause(db, content_id):
        return False

    _check_again(db, probe, source_id)

    return True


def _is_in_pause(db: Session, content_id: UUID) -> bool:
    """A file that fails round after round is tried less and less often.

    The first new try comes with the next round, the one after it a round later, then three, seven.
    """
    rounds, last_ended_at = db.execute(
        select(func.count(), func.max(Job.finished_at)).where(
            Job.kind == CHECK_JOB, Job.dedupe_key == str(content_id), Job.state == "failed"
        )
    ).one()

    if last_ended_at is None:
        return False

    pause = min(STUCK_ROUND * (2 ** (min(rounds, 10) - 1) - 1), LONGEST_STUCK_PAUSE)

    return bool(clock.now() - last_ended_at < pause)


def get_facts(db: Session, content_ids: Collection[UUID]) -> dict[UUID, VideoFacts]:
    """Only for contents that are known as videos. A video that was not checked yet is `pending`."""
    if not content_ids:
        return {}

    probes = db.scalars(select(MediaProbe).where(MediaProbe.content_id.in_(content_ids))).all()
    spans = _spans_by_content(db, [probe.content_id for probe in probes])

    return {probe.content_id: _facts(probe, spans.get(probe.content_id, [])) for probe in probes}


def list_problems(db: Session) -> list[VideoProblem]:
    """Videos that cannot be read, or not completely."""
    probes = db.scalars(
        select(MediaProbe)
        .where(MediaProbe.state.in_(("failed", "partial")))
        .order_by(MediaProbe.probed_at.desc(), MediaProbe.content_id)
    ).all()
    spans = _spans_by_content(db, [probe.content_id for probe in probes])

    return [
        VideoProblem(
            content_id=probe.content_id,
            kind=_problem_kind(probe),
            detail=probe.error_detail or "Part of this video cannot be read.",
            duration_ms=probe.duration_ms,
            readable_until_ms=first_failure_ms(spans.get(probe.content_id, [])),
        )
        for probe in probes
    ]


def _problem_kind(probe: MediaProbe) -> Literal["unreadable", "damaged", "not_checked"]:
    if took_too_long(probe):
        return "not_checked"

    return "unreadable" if probe.state == "failed" else "damaged"


def open_video(db: Session, content_id: UUID) -> OpenVideo:
    """Raises `ContentUnavailable`, or `MediaToolError` when the video was not checked or is unreadable."""
    probe = db.get(MediaProbe, content_id)

    if probe is None or probe.state not in ("ok", "partial"):
        raise MediaToolError("not_a_video", "This video was not checked yet, or it cannot be read.")

    handle = open_content(db, content_id)

    return OpenVideo(
        handle=handle,
        file=video_file(probe, handle.local_path()),
        duration_ms=probe.duration_ms,
        spans=tuple(get_spans(db, content_id)),
    )


def extract_frame(
    video: OpenVideo,
    at_ms: int,
    output: Path,
    *,
    scratch_dir: Path,
    max_width: int | None = None,
    check_stop: StopCheck | None = None,
    tools: MediaTools | None = None,
    read_bytes: ReadBytes | None = None,
) -> FrameImage:
    """Saves the picture that is on screen at `at_ms` as a PNG, at full size unless `max_width` is set.

    Slow: call it outside a database transaction. Raises `MediaToolError`: `no_frame` for a damaged part,
    `source_unreadable` when the file could not be read reliably.
    """
    tools = tools or FFmpegTools(scratch_dir, check_stop)

    if is_failed_at(video.spans, at_ms):
        raise _no_frame()

    checker = PartChecker(
        tools,
        video.file,
        video.handle.facts.size_bytes,
        video.duration_ms,
        read_bytes or (lambda start, end: read_directly(video.handle, start, end, check_stop or _go_on)),
    )
    look_back_ms = LOOK_BACK_MS

    while True:
        part = checker.decode(
            max(at_ms - look_back_ms, 0),
            at_ms + ROUNDING_MS + 1,
            # The tools can stop early without a word, and then an older picture seems to be the last one.
            lambda part: part.reported_errors or not _lasts_until(_picture_at(part, at_ms), at_ms),
        )
        shown = _picture_at(part, at_ms)

        if shown is not None or part.reported_errors or look_back_ms >= at_ms:
            break

        # A still screen. MP4 can jump to the picture after it, which is stored before its time.
        look_back_ms *= LOOK_BACK_GROWTH

    if shown is None:
        # The picture that belongs here is damaged.
        if part.reported_errors:
            raise _no_frame()

        # A video that starts with sound shows its first picture from the start.
        first = tools.extract_frame(video.file, 0, output, max_width=max_width)

        if first.at_ms <= at_ms:
            raise _no_frame()

        return first

    # The same: an earlier picture must not take its place.
    if part.reported_errors and not _lasts_until(shown, at_ms):
        raise _no_frame()

    try:
        image = tools.extract_frame(video.file, shown.start_ms - 0.5, output, max_width=max_width)
    except MediaToolError as problem:
        if problem.code != "no_frame" or part.reported_errors:
            raise

        # The decode just found this picture, so the tool may have stopped on a read error without a
        # word. When the file can be read and the result is the same again, it is about the file.
        checker.read_part_directly(part, max(at_ms - look_back_ms, 0), at_ms + ROUNDING_MS + 1)
        image = tools.extract_frame(video.file, shown.start_ms - 0.5, output, max_width=max_width)

    if image.at_ms > at_ms + ROUNDING_MS:
        raise _no_frame()

    return image


def _picture_at(part: DecodedPart, at_ms: int) -> DecodedFrame | None:
    """The last picture that starts before or at this time, with how long it is shown."""
    frames = [frame for frame in part.video if frame.start_ms <= at_ms + ROUNDING_MS]
    shown = frames[-1] if frames else part.held

    if shown is None:
        return None

    return replace(shown, duration_ms=shown.duration_ms or typical_frame_ms(frames))


def _lasts_until(shown: DecodedFrame | None, at_ms: int) -> bool:
    return shown is not None and shown.start_ms + 1.5 * (shown.duration_ms or 0) >= at_ms


def _go_on() -> None:
    pass


# ---------------------------------------------------------------- reading


def get_probe(db: Session, content_id: UUID) -> MediaProbe:
    probe = db.get(MediaProbe, content_id)

    if probe is None:
        raise NotFound("This video is not in the library.", code="video_not_found")

    return probe


def get_spans(db: Session, content_id: UUID) -> list[Span]:
    return _spans_by_content(db, [content_id]).get(content_id, [])


def get_streams(probe: MediaProbe) -> list[Stream]:
    return [Stream.model_validate(stream) for stream in probe.streams or []]


def video_file(probe: MediaProbe, path: Path) -> VideoFile:
    picture = playback.picture_stream(get_streams(probe))

    return VideoFile(
        path=path,
        start_offset_ms=probe.start_offset_ms or 0,
        video_stream=0 if picture is None else picture.index,
        frame_rate=probe.frame_rate,
    )


def get_size(db: Session, content_id: UUID) -> int:
    return db.get_one(Content, content_id).size_bytes


def get_assets(db: Session, content_id: UUID, kind: AssetKind) -> list[DerivedAsset]:
    statement = select(DerivedAsset).where(DerivedAsset.content_id == content_id, DerivedAsset.kind == kind)

    return list(db.scalars(statement.order_by(DerivedAsset.config_key, DerivedAsset.number)))


def get_availability(db: Session, content_id: UUID) -> Literal["available"] | UnavailableReason:
    try:
        open_content(db, content_id)
    except ContentUnavailable as problem:
        return problem.reason

    return "available"


def describe_work(db: Session, state: AssetState, job_id: UUID | None) -> WorkState:
    """A result that is still pending, told apart by what its job is doing."""
    if state != "pending":
        return state

    job = None if job_id is None else db.get(Job, job_id)

    if job is None or job.state in ("queued", "paused", "succeeded"):
        return "waiting"

    return job.state


def describe_full_check(db: Session, probe: MediaProbe) -> WorkState:
    if probe.full_check_job_id is None:
        return "not_made" if probe.full_checked_at is None else "ready"

    job = db.get(Job, probe.full_check_job_id)

    if job is None or job.state == "succeeded":
        return "not_made" if probe.full_checked_at is None else "ready"

    return "waiting" if job.state in ("queued", "paused") else job.state


def asset_file(asset: DerivedAsset) -> Path | None:
    if asset.state != "ready":
        return None

    return store.find_file(store.store_root(asset.store), asset.relative_path)


def is_preview_outdated(db: Session, probe: MediaProbe, asset: DerivedAsset) -> bool:
    """Whether a later check found other damage than this version was made with."""
    made_with = asset.detail or {}
    end_ms, left_out = failures_to_leave_out(get_spans(db, probe.content_id), probe.duration_ms)

    return (made_with.get("covers_until_ms"), made_with.get("left_out")) != (
        end_ms,
        [list(damage) for damage in left_out],
    )


def asset_job_id(asset: DerivedAsset) -> UUID | None:
    job_id = (asset.detail or {}).get("job_id")

    return None if job_id is None else UUID(job_id)


def frame_root(frame: SavedFrame) -> Path:
    settings = get_settings()

    return settings.saved_dir if frame.kept else settings.cache_dir


def get_frame(db: Session, frame_id: UUID) -> SavedFrame:
    frame = db.get(SavedFrame, frame_id)

    if frame is None or frame.deleted_at is not None:
        raise NotFound("This picture is not in the app any more.", code="frame_not_found")

    return frame


def list_kept_frames(db: Session, content_id: UUID) -> list[SavedFrame]:
    return list(
        db.scalars(
            select(SavedFrame)
            .where(SavedFrame.content_id == content_id, SavedFrame.kept, SavedFrame.deleted_at.is_(None))
            .order_by(SavedFrame.at_ms, SavedFrame.id)
        )
    )


def open_for_api(db: Session, content_id: UUID) -> ContentHandle:
    """Like `open_content`, with an answer for the owner when the file cannot be read."""
    try:
        return open_content(db, content_id)
    except ContentUnavailable as problem:
        raise unavailable_error(problem.reason) from problem


def unavailable_error(reason: UnavailableReason) -> AppError:
    if reason == "unknown":
        return NotFound("This file is not in the library.", code="file_not_found")

    if reason == "missing":
        return NotFound("This file is no longer at its place.", code="file_missing")

    if reason == "changed":
        return Conflict("This file changed since the last scan. Scan its folder first.", code="file_changed")

    detail = {
        "offline": "The source of this file is offline. It works again when the source is back.",
        "denied": "The app has no access to this file.",
    }.get(reason, "This file cannot be read right now.")

    return Unavailable(detail, code=f"file_{reason}", title="Temporarily unavailable")


# ---------------------------------------------------------------- requests of the owner


def request_full_check(db: Session, content_id: UUID) -> UUID:
    """Queues reading the whole video. Returns the job, which is the running one when there is one.

    When even the first check took too long, that one is tried again first.
    """
    probe = get_probe(db, content_id)

    if took_too_long(probe):
        source_id = open_for_api(db, content_id).entry.source_id

        return _check_again(db, probe, source_id, by_owner=True)

    _require_checked(db, content_id)
    handle = open_for_api(db, content_id)

    asked_event_id: UUID | None = None

    if describe_full_check(db, probe) not in ("waiting", "running"):
        event = activity.record(
            db,
            actor=activity.OWNER,
            action="media.full_check_requested",
            target_type="content",
            target_id=content_id,
            target_label=handle.entry.name,
            outcome="pending",
            summary="Asked to check the whole video",
            source=ACTIVITY_SOURCE,
        )
        asked_event_id = event.id

    return queue_full_check(db, probe, handle.entry.source_id, by_owner=True, asked_event_id=asked_event_id)


def queue_full_check(
    db: Session,
    probe: MediaProbe,
    source_id: UUID,
    *,
    by_owner: bool = False,
    asked_event_id: UUID | None = None,
) -> UUID:
    job = db.get(Job, probe.full_check_job_id) if probe.full_check_job_id else None

    # Asking again must not make a running check start over afterwards.
    if job is not None and job.state in ("queued", "running", "paused"):
        return job.id

    actor = activity.OWNER if by_owner else activity.APP
    job = _enqueue_for_content(
        db, FULL_CHECK_JOB, probe.content_id, source_id, FULL_CHECK_PRIORITY, actor=actor
    )
    job.asked_event_id = asked_event_id
    probe.full_check_job_id = job.id
    db.flush()

    return job.id


def choose_version(
    probe: MediaProbe, audio_track: int | None = None, *, convert_picture: bool = False
) -> Version:
    """`audio_track` None: the default one."""
    streams = get_streams(probe)
    tracks = {stream.index for stream in playback.audio_streams(streams)}

    if audio_track is None:
        audio_track = playback.default_audio_track(streams)
    elif audio_track not in tracks:
        raise InvalidRequest("This video has no such sound track.", code="unknown_audio_track")

    return playback.choose_version(
        probe.container or "", streams, audio_track, convert_picture=convert_picture
    )


def request_preview(
    db: Session, content_id: UUID, audio_track: int | None, *, convert_picture: bool
) -> DerivedAsset:
    """Queues a version for the browser, or returns the one that is there or on its way.

    An outdated version is made again, and stays available until the new one is ready.
    """
    probe = _require_checked(db, content_id)
    version = choose_version(probe, audio_track, convert_picture=convert_picture)

    if version.is_original:
        raise Conflict("Browsers can play the original of this video.", code="preview_not_needed")

    asset = lock_asset(db, content_id, "preview", version.config_key)

    is_there = asset_file(asset) is not None

    if is_there and not is_preview_outdated(db, probe, asset):
        return asset

    if (is_there or asset.state == "pending") and _is_active(db, asset_job_id(asset)):
        return asset

    handle = open_for_api(db, content_id)
    needed_bytes = playback.estimate_size(
        version, original_bytes=handle.facts.size_bytes, duration_ms=probe.duration_ms
    )

    if needed_bytes is not None and needed_bytes > store.free_bytes(get_settings().derived_dir):
        raise AppError(
            "There is not enough free space to make this version.",
            code="not_enough_space",
            title="Not enough space",
            status=507,
        )

    event = activity.record(
        db,
        actor=activity.OWNER,
        action="media.preview_requested",
        target_type="content",
        target_id=content_id,
        target_label=handle.entry.name,
        outcome="pending",
        summary="Asked for a version that browsers can play",
        changes={"picture": version.picture, "sound": version.sound, "audio_track": version.audio_track},
        source=ACTIVITY_SOURCE,
    )

    if not is_there:
        asset.state = "pending"
        asset.detail = None

    asset.error_code = None
    db.flush()

    job = _enqueue(db, PREVIEW_JOB, AssetPayload(asset_id=asset.id), handle.entry.source_id, content_id)
    job.asked_event_id = event.id
    asset.detail = {
        **(asset.detail or {}),
        "audio_track": version.audio_track,
        "convert_picture": convert_picture,
        "job_id": str(job.id),
    }
    db.flush()

    return asset


def request_frame(db: Session, content_id: UUID, at_ms: int, *, keep: bool) -> SavedFrame:
    """Queues saving one picture. A second request for the same one returns the first."""
    probe = _require_checked(db, content_id)

    if probe.duration_ms is not None and at_ms > probe.duration_ms:
        raise InvalidRequest("This moment is after the end of the video.", code="position_out_of_range")

    if is_failed_at(get_spans(db, content_id), at_ms):
        raise Conflict("The video is damaged at this moment.", code="position_damaged")

    db.execute(
        insert(SavedFrame)
        .values(id=new_id(), content_id=content_id, at_ms=at_ms, kept=keep, state="pending")
        .on_conflict_do_nothing()
    )
    frame = db.scalars(
        select(SavedFrame)
        .where(
            SavedFrame.content_id == content_id,
            SavedFrame.at_ms == at_ms,
            SavedFrame.kept == keep,
            SavedFrame.deleted_at.is_(None),
        )
        .with_for_update()
    ).one()

    if not keep:
        frame.expires_at = clock.now() + DOWNLOADED_FRAME_LIFETIME

    is_there = frame.state == "ready" and store.find_file(frame_root(frame), frame.relative_path) is not None

    if is_there or (frame.state == "pending" and _is_active(db, frame.job_id)):
        return frame

    handle = open_for_api(db, content_id)
    frame.state = "pending"
    frame.error_code = None
    db.flush()

    job = _enqueue(db, SAVE_FRAME_JOB, FramePayload(frame_id=frame.id), handle.entry.source_id, content_id)
    frame.job_id = job.id
    db.flush()

    return frame


def remove_frame(db: Session, frame_id: UUID) -> SavedFrame:
    """Takes a kept picture out of the app. Its file stays, so this can be undone."""
    frame = _lock_kept_frame(db, frame_id)

    if frame.deleted_at is not None:
        return frame

    event = activity.record(
        db,
        actor=activity.OWNER,
        action="media.frame_removed",
        target_type="saved_frame",
        target_id=frame.id,
        summary="Removed a saved picture",
        changes={"content_id": frame.content_id, "at_ms": frame.at_ms},
        source=ACTIVITY_SOURCE,
    )
    frame.deleted_at = clock.now()
    frame.removed_event_id = event.id
    db.flush()

    return frame


def restore_frame(db: Session, frame_id: UUID) -> SavedFrame:
    frame = _lock_kept_frame(db, frame_id)

    if frame.deleted_at is None:
        return frame

    kept_again = select(SavedFrame.id).where(
        SavedFrame.content_id == frame.content_id,
        SavedFrame.at_ms == frame.at_ms,
        SavedFrame.kept,
        SavedFrame.deleted_at.is_(None),
    )

    if db.scalars(kept_again).first() is not None:
        raise Conflict("This picture was saved again in the meantime.", code="frame_saved_again")

    activity.record(
        db,
        actor=activity.OWNER,
        action="media.frame_restored",
        target_type="saved_frame",
        target_id=frame.id,
        summary="Put back a saved picture",
        changes={"content_id": frame.content_id, "at_ms": frame.at_ms},
        source=ACTIVITY_SOURCE,
        corrects_event_id=frame.removed_event_id,
    )
    frame.deleted_at = None
    frame.removed_event_id = None
    db.flush()

    return frame


# ---------------------------------------------------------------- pictures


def refresh_pictures(
    db: Session, probe: MediaProbe, source_id: UUID | None = None, *, try_failed_again: bool = False
) -> None:
    """Queues the thumbnail and seek sheets that are not there, also when their files were deleted.

    Work that failed or was cancelled is left alone: otherwise every page view would start it again.
    """
    wanted: dict[tuple[AssetKind, str], DerivedAsset | None] = {("thumbnail", pictures.THUMBNAIL_KEY): None}

    for index in range(pictures.plan_sheets(probe.duration_ms).sheet_count):
        wanted["seek_sheet", pictures.sheet_key(index)] = None

    for kind in ("thumbnail", "seek_sheet"):
        for asset in get_assets(db, probe.content_id, kind):
            if (kind, asset.config_key) in wanted:
                wanted[kind, asset.config_key] = asset

    missing = [
        key for key, asset in wanted.items() if asset is None or _needs_work(db, asset, try_failed_again)
    ]

    if not missing:
        return

    if source_id is None:
        try:
            source_id = open_content(db, probe.content_id).entry.source_id
        except ContentUnavailable:
            return

    for kind, config_key in missing:
        lock_asset(db, probe.content_id, kind, config_key).state = "pending"

    db.flush()
    job = _enqueue_for_content(db, PICTURES_JOB, probe.content_id, source_id, PICTURES_PRIORITY)

    for kind, config_key in missing:
        lock_asset(db, probe.content_id, kind, config_key).detail = {"job_id": str(job.id)}

    db.flush()


def replace_spans(db: Session, content_id: UUID, spans: Iterable[Span]) -> None:
    db.execute(delete(ReadableRange).where(ReadableRange.content_id == content_id))
    db.add_all(
        ReadableRange(
            content_id=content_id,
            start_ms=span.start_ms,
            end_ms=span.end_ms,
            state=span.state,
            method=span.method,
        )
        for span in spans
    )
    db.flush()


# ---------------------------------------------------------------- helpers


def _require_checked(db: Session, content_id: UUID) -> MediaProbe:
    probe = get_probe(db, content_id)

    if probe.state == "pending":
        raise Conflict("This video is not checked yet. Try again in a moment.", code="video_not_checked")

    if took_too_long(probe):
        raise Conflict(
            "Checking this video took too long. Ask for a full check to try again.",
            code="video_check_too_slow",
        )

    if probe.state == "failed":
        raise Conflict("The app cannot read this video.", code="video_unreadable")

    return probe


def took_too_long(probe: MediaProbe) -> bool:
    """Nothing is known about the file then, so it is worth another try."""
    return probe.state == "failed" and probe.error_code == SLOW_CHECK


def _check_again(db: Session, probe: MediaProbe, source_id: UUID, *, by_owner: bool = False) -> UUID:
    probe.state = "pending"
    probe.error_code = None
    probe.error_detail = None
    db.flush()

    return _enqueue_for_content(
        db,
        CHECK_JOB,
        probe.content_id,
        source_id,
        OWNER_PRIORITY if by_owner else CHECK_PRIORITY,
        actor=activity.OWNER if by_owner else activity.APP,
    ).id


def _enqueue_for_content(
    db: Session,
    kind: str,
    content_id: UUID,
    source_id: UUID,
    priority: int,
    *,
    actor: activity.Actor = activity.APP,
) -> Job:
    return jobs.enqueue(
        db,
        kind,
        ContentPayload(content_id=content_id),
        dedupe_key=str(content_id),
        priority=priority,
        requested_by=actor,
        source_id=source_id,
        target_type="content",
        target_id=str(content_id),
    )


def _enqueue(
    db: Session, kind: str, payload: AssetPayload | FramePayload, source_id: UUID, content_id: UUID
) -> Job:
    """For something the owner is waiting for."""
    key = payload.asset_id if isinstance(payload, AssetPayload) else payload.frame_id

    return jobs.enqueue(
        db,
        kind,
        payload,
        dedupe_key=str(key),
        priority=OWNER_PRIORITY,
        requested_by=activity.OWNER,
        source_id=source_id,
        target_type="content",
        target_id=str(content_id),
    )


def _needs_work(db: Session, asset: DerivedAsset, try_failed_again: bool) -> bool:
    """Whether no job is making this picture, although it should be there."""
    if asset.state == "ready":
        return asset_file(asset) is None

    if asset.state == "failed":
        return False

    work = describe_work(db, asset.state, asset_job_id(asset))
    ended_without_result = work in ("failed", "cancelled")

    return try_failed_again if ended_without_result else not _is_active(db, asset_job_id(asset))


def _is_active(db: Session, job_id: UUID | None) -> bool:
    job = None if job_id is None else db.get(Job, job_id)

    return job is not None and job.state in ("queued", "running", "paused")


def lock_asset(db: Session, content_id: UUID, kind: AssetKind, config_key: str) -> DerivedAsset:
    """The record of a made file, added when it is new. Locked until the transaction ends.

    Of two previews with the same key, the chosen one.
    """
    db.execute(
        insert(DerivedAsset)
        .values(
            id=new_id(),
            content_id=content_id,
            kind=kind,
            config_key=config_key,
            state="pending",
            store="derived",
        )
        .on_conflict_do_nothing()
    )

    # All with this key, and the choice is only made after the wait: another transaction may just be choosing
    # the other one.
    assets = db.scalars(
        select(DerivedAsset)
        .where(
            DerivedAsset.content_id == content_id,
            DerivedAsset.kind == kind,
            DerivedAsset.config_key == config_key,
        )
        .order_by(DerivedAsset.number)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()

    return next(asset for asset in assets if asset.is_chosen)


def lock_asset_by_id(db: Session, asset_id: UUID) -> DerivedAsset:
    """For work on one certain preview, whether it is the chosen one or not."""
    return db.scalars(select(DerivedAsset).where(DerivedAsset.id == asset_id).with_for_update()).one()


def _lock_kept_frame(db: Session, frame_id: UUID) -> SavedFrame:
    frame = db.scalars(
        select(SavedFrame).where(SavedFrame.id == frame_id, SavedFrame.kept).with_for_update()
    ).one_or_none()

    if frame is None:
        raise NotFound("This picture is not in the app.", code="frame_not_found")

    return frame


def _spans_by_content(db: Session, content_ids: Collection[UUID]) -> dict[UUID, list[Span]]:
    if not content_ids:
        return {}

    rows = db.scalars(
        select(ReadableRange)
        .where(ReadableRange.content_id.in_(content_ids))
        .order_by(ReadableRange.content_id, ReadableRange.start_ms)
    )
    spans: dict[UUID, list[Span]] = {}

    for row in rows:
        spans.setdefault(row.content_id, []).append(Span(row.start_ms, row.end_ms, row.state, row.method))

    return spans


def _facts(probe: MediaProbe, spans: list[Span]) -> VideoFacts:
    failed_ms = sum(span.length_ms for span in spans if span.state == "failed")

    return VideoFacts(
        state=probe.state,
        duration_ms=probe.duration_ms,
        playable_ms=None if probe.duration_ms is None else max(probe.duration_ms - failed_ms, 0),
        readable_until_ms=first_failure_ms(spans),
        width=probe.width,
        height=probe.height,
        video_codec=probe.video_codec,
        audio_track_count=probe.audio_track_count,
        embedded_creation_time=(probe.tags or {}).get("creation_time"),
    )


def _no_frame() -> MediaToolError:
    return MediaToolError("no_frame", "There is no readable picture at this moment of the video.")
