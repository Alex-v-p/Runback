"""Videos for the player: details, bytes, pictures, versions for the browser, saved pictures.

Everything is addressed by content id, so an address keeps working when a file is renamed or moved.
"""

from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi import Path as FromPath
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from starlette.responses import Response, StreamingResponse

from runback.core.config import get_settings
from runback.core.db import DbSession
from runback.core.errors import AppError, NotFound
from runback.media import pictures, playback, service, store
from runback.media.contracts import DurationSource
from runback.media.delivery import DOWNLOAD_TYPE, FileToSend, send_file, video_mime_type
from runback.media.models import DerivedAsset, MediaProbe, ProbeState, RangeState, SavedFrame
from runback.media.ranges import Span, first_failure_ms, is_failed_at
from runback.media.service import WorkState
from runback.sources.contracts import ContentHandle, FileSourceError, UnavailableReason
from runback.sources.service import REASON_BY_FILE_ERROR

router = APIRouter(prefix="/media", tags=["media"])

# Pictures only change when the app makes them again.
PICTURE_CACHE = "private, max-age=3600"

BINARY: dict[int | str, dict[str, Any]] = {
    200: {"description": "The whole file.", "content": {DOWNLOAD_TYPE: {}}},
    206: {"description": "The requested bytes.", "content": {DOWNLOAD_TYPE: {}}},
    304: {"description": "The browser already has this version."},
    416: {"description": "The range starts after the end of the file."},
}
PICTURE: dict[int | str, dict[str, Any]] = {
    200: {"description": "The picture.", "content": {"image/jpeg": {}}},
    304: {"description": "The browser already has this version."},
}


# ---------------------------------------------------------------- answers


class AudioTrack(BaseModel):
    """`index` is the track's number in the file. The name is only there when the file has one."""

    index: int
    name: str | None
    language: str | None
    channels: int | None
    codec: str
    is_default: bool


class SubtitleTrack(BaseModel):
    index: int
    name: str | None
    language: str | None
    codec: str


class ChapterMark(BaseModel):
    """A mark that the file itself holds, not one of the owner's."""

    start_ms: int
    end_ms: int
    title: str | None


class VideoRange(BaseModel):
    start_ms: int
    end_ms: int
    state: RangeState


class FullCheck(BaseModel):
    state: WorkState
    checked_at: datetime | None
    job_id: UUID | None


class PreviewGap(BaseModel):
    start_ms: int
    end_ms: int


class PlaybackVersion(BaseModel):
    """How one sound track can be played. `original`: the recording itself, untouched."""

    kind: Literal["original", "preview"]
    audio_track: int | None
    picture: playback.Handling
    sound: playback.Handling
    # Lines of the converted picture; None when it is unchanged.
    height: int | None
    state: WorkState
    preview_id: UUID | None
    job_id: UUID | None
    size_bytes: int | None
    estimated_bytes: int | None
    # A later check found other damage than this preview was made with. It still plays; asking for it again
    # makes a new one, and `job_id` is that work.
    is_outdated: bool
    # Where a preview stops because nothing after it can be read.
    covers_until_ms: int | None
    # Where a preview has no picture of its own, because of damage. All other times are those of the
    # recording.
    gaps: list[PreviewGap]


class Playback(BaseModel):
    default_audio_track: int | None
    # One per sound track, the default track first.
    versions: list[PlaybackVersion]
    # For when the browser cannot play the default version after all; None when that is this one.
    fallback: PlaybackVersion | None
    free_bytes: int


class VideoDetails(BaseModel):
    content_id: UUID
    state: ProbeState
    availability: Literal["available"] | UnavailableReason
    error_code: str | None
    error_detail: str | None
    container: str | None
    # As declared by the file. No proof that the end can be played: see `ranges`.
    duration_ms: int | None
    duration_source: DurationSource | None
    # As shown, so with the rotation applied.
    width: int | None
    height: int | None
    frame_rate: float | None
    variable_frame_rate: bool | None
    video_codec: str | None
    audio_tracks: list[AudioTrack]
    subtitle_tracks: list[SubtitleTrack]
    chapters: list[ChapterMark]
    ranges: list[VideoRange]
    readable_until_ms: int | None
    full_check: FullCheck
    thumbnail: WorkState
    # None until the video was checked, and for a video that cannot be read.
    playback: Playback | None


class SeekSheet(BaseModel):
    """One picture with a grid of frames, row by row, `columns` wide."""

    index: int
    state: WorkState
    columns: int
    frame_width: int | None
    frame_height: int | None
    # When each frame appears in the video. None: that place is damaged and its cell must not be shown.
    frames: list[int | None]


class SeekSheets(BaseModel):
    interval_ms: int
    sheets: list[SeekSheet]


class PreviewRequest(BaseModel):
    audio_track: int | None = Field(default=None, description="None: the default track.")
    convert_picture: bool = Field(
        default=False, description="The browser could not play the unchanged picture."
    )


class FrameRequest(BaseModel):
    at_ms: int = Field(ge=0, le=2**53)
    keep: bool = Field(default=True, description="False: only to download; it is removed after a day.")


class SavedPicture(BaseModel):
    id: UUID
    content_id: UUID
    at_ms: int
    # The time of the picture itself, once it is made.
    frame_ms: int | None
    kept: bool
    state: WorkState
    job_id: UUID | None
    error_code: str | None
    width: int | None
    height: int | None
    size_bytes: int | None
    created_at: datetime


class SavedPictures(BaseModel):
    items: list[SavedPicture]


class QueuedJob(BaseModel):
    job_id: UUID


# ---------------------------------------------------------------- saved pictures
# Before the routes with a content id, which would otherwise take these addresses.


@router.get("/frames/{frame_id}")
def get_saved_frame(frame_id: UUID, db: DbSession) -> SavedPicture:
    return _saved_picture(db, service.get_frame(db, frame_id))


@router.get("/frames/{frame_id}/file", response_class=StreamingResponse, responses=BINARY)
def get_saved_frame_file(frame_id: UUID, request: Request, db: DbSession, download: bool = False) -> Response:
    frame = service.get_frame(db, frame_id)
    file = store.find_file(service.frame_root(frame), frame.relative_path) if frame.state == "ready" else None

    if file is None:
        raise NotFound("This picture is not ready.", code="picture_not_ready")

    name = f"frame-{frame.frame_ms}.png" if download else None

    return _send_own_file(request, file, "image/png", download_name=name)


@router.delete("/frames/{frame_id}")
def delete_saved_frame(frame_id: UUID, db: DbSession) -> SavedPicture:
    """Can be undone with `restore`."""
    return _saved_picture(db, service.remove_frame(db, frame_id))


@router.post("/frames/{frame_id}/restore")
def restore_saved_frame(frame_id: UUID, db: DbSession) -> SavedPicture:
    return _saved_picture(db, service.restore_frame(db, frame_id))


@router.get("/previews/{preview_id}/file", response_class=StreamingResponse, responses=BINARY)
def get_preview_file(preview_id: UUID, request: Request, db: DbSession) -> Response:
    asset = db.get(DerivedAsset, preview_id)
    file = service.asset_file(asset) if asset is not None and asset.kind == "preview" else None

    if file is None:
        raise NotFound("This version is not made yet, or it was cleared.", code="preview_not_ready")

    return _send_own_file(request, file, "video/mp4")


# ---------------------------------------------------------------- one video


@router.get("/{content_id}")
def get_video(content_id: UUID, db: DbSession) -> VideoDetails:
    probe = service.get_probe(db, content_id)
    is_readable = probe.state in ("ok", "partial")

    if is_readable:
        service.refresh_pictures(db, probe)

    streams = service.get_streams(probe)
    spans = service.get_spans(db, content_id)
    is_turned = probe.rotation in (90, 270)

    return VideoDetails(
        content_id=content_id,
        state=probe.state,
        availability=service.get_availability(db, content_id),
        error_code=probe.error_code,
        error_detail=probe.error_detail,
        container=probe.container,
        duration_ms=probe.duration_ms,
        duration_source=probe.duration_source,
        width=probe.height if is_turned else probe.width,
        height=probe.width if is_turned else probe.height,
        frame_rate=probe.frame_rate,
        variable_frame_rate=probe.variable_frame_rate,
        video_codec=probe.video_codec,
        audio_tracks=[
            AudioTrack.model_validate(stream.model_dump()) for stream in playback.audio_streams(streams)
        ],
        subtitle_tracks=[
            SubtitleTrack.model_validate(stream.model_dump())
            for stream in streams
            if stream.kind == "subtitle"
        ],
        chapters=[ChapterMark.model_validate(chapter) for chapter in probe.chapters or []],
        ranges=[VideoRange(start_ms=span.start_ms, end_ms=span.end_ms, state=span.state) for span in spans],
        readable_until_ms=first_failure_ms(spans),
        full_check=FullCheck(
            state=service.describe_full_check(db, probe),
            checked_at=probe.full_checked_at,
            job_id=probe.full_check_job_id,
        ),
        thumbnail=_thumbnail_state(db, content_id),
        playback=_playback(db, probe) if is_readable else None,
    )


@router.head("/{content_id}/file", include_in_schema=False)
@router.get("/{content_id}/file", response_class=StreamingResponse, responses=BINARY)
def get_original_video(content_id: UUID, request: Request, db: DbSession, download: bool = False) -> Response:
    """The recording itself, byte for byte. Anything that is not a known video is only a download."""
    handle = service.open_for_api(db, content_id)

    try:
        file = handle.open()
    except FileSourceError as error:
        raise service.unavailable_error(REASON_BY_FILE_ERROR[error.code]) from error

    try:
        _ensure_same_file(handle)
        mime_type = video_mime_type(file)
    except OSError as error:
        file.close()
        raise service.unavailable_error("offline") from error
    except BaseException:
        file.close()
        raise

    description = FileToSend(
        size_bytes=handle.facts.size_bytes,
        # A content is one exact set of bytes, wherever its copies are.
        etag=content_id.hex,
        modified_at=handle.facts.modified_at,
        mime_type=mime_type or DOWNLOAD_TYPE,
        download_name=handle.entry.name if download or mime_type is None else None,
    )

    return send_file(request, file, description)


@router.get("/{content_id}/thumbnail", response_class=StreamingResponse, responses=PICTURE)
def get_video_thumbnail(content_id: UUID, request: Request, db: DbSession) -> Response:
    return _send_picture(request, db, content_id, "thumbnail", pictures.THUMBNAIL_KEY)


@router.get("/{content_id}/seek-sheets")
def list_seek_sheets(content_id: UUID, db: DbSession) -> SeekSheets:
    """Small pictures along the timeline, for showing where a jump will land."""
    probe = service.get_probe(db, content_id)

    if probe.state not in ("ok", "partial"):
        return SeekSheets(interval_ms=pictures.SHORTEST_INTERVAL_MS, sheets=[])

    service.refresh_pictures(db, probe)
    plan = pictures.plan_sheets(probe.duration_ms)
    spans = service.get_spans(db, content_id)
    assets = service.get_assets(db, content_id, "seek_sheet")
    keys = {pictures.sheet_key(index): index for index in range(plan.sheet_count)}

    return SeekSheets(
        interval_ms=plan.interval_ms,
        sheets=[
            _seek_sheet(db, plan, keys[asset.config_key], asset, spans)
            for asset in assets
            if asset.config_key in keys
        ],
    )


@router.get("/{content_id}/seek-sheets/{index}", response_class=StreamingResponse, responses=PICTURE)
def get_seek_sheet(
    content_id: UUID, index: Annotated[int, FromPath(ge=0, le=9999)], request: Request, db: DbSession
) -> Response:
    return _send_picture(request, db, content_id, "seek_sheet", pictures.sheet_key(index))


@router.post("/{content_id}/full-check", status_code=202)
def start_full_check(content_id: UUID, db: DbSession) -> QueuedJob:
    """Reads the whole video to find out which parts can be played."""
    return QueuedJob(job_id=service.request_full_check(db, content_id))


@router.post("/{content_id}/previews", status_code=202)
def create_preview(content_id: UUID, wanted: PreviewRequest, db: DbSession) -> PlaybackVersion:
    """Makes a version that browsers can play. `playback` in the details says what it will change."""
    asset = service.request_preview(
        db, content_id, wanted.audio_track, convert_picture=wanted.convert_picture
    )
    probe = service.get_probe(db, content_id)
    version = service.choose_version(probe, wanted.audio_track, convert_picture=wanted.convert_picture)

    return _playback_version(db, probe, version, {asset.config_key: asset}, original_bytes=None)


@router.get("/{content_id}/frames")
def list_saved_frames(content_id: UUID, db: DbSession) -> SavedPictures:
    service.get_probe(db, content_id)
    frames = service.list_kept_frames(db, content_id)

    return SavedPictures(items=[_saved_picture(db, frame) for frame in frames])


@router.post("/{content_id}/frames", status_code=202)
def save_video_frame(content_id: UUID, wanted: FrameRequest, db: DbSession) -> SavedPicture:
    """Saves the picture that is on screen at this moment, at full size."""
    return _saved_picture(db, service.request_frame(db, content_id, wanted.at_ms, keep=wanted.keep))


# ---------------------------------------------------------------- putting answers together


def _playback(db: Session, probe: MediaProbe) -> Playback:
    streams = service.get_streams(probe)
    default_track = playback.default_audio_track(streams)
    other_tracks = [track.index for track in playback.audio_streams(streams) if track.index != default_track]
    previews = {
        asset.config_key: asset
        for asset in service.get_assets(db, probe.content_id, "preview")
        if asset.is_chosen
    }
    original_bytes = service.get_size(db, probe.content_id)

    def describe(version: playback.Version) -> PlaybackVersion:
        return _playback_version(db, probe, version, previews, original_bytes=original_bytes)

    default_version = service.choose_version(probe)
    fallback = service.choose_version(probe, convert_picture=True)

    return Playback(
        default_audio_track=default_track,
        versions=[
            describe(default_version),
            *(describe(service.choose_version(probe, track)) for track in other_tracks),
        ],
        fallback=None if fallback == default_version else describe(fallback),
        free_bytes=store.free_bytes(get_settings().derived_dir),
    )


def _playback_version(
    db: Session,
    probe: MediaProbe,
    version: playback.Version,
    previews: dict[str, DerivedAsset],
    *,
    original_bytes: int | None,
) -> PlaybackVersion:
    asset = None if version.is_original else previews.get(version.config_key)
    state: WorkState = "ready" if version.is_original else "not_made"

    if asset is not None:
        was_cleared = asset.state == "ready" and service.asset_file(asset) is None
        state = (
            "not_made" if was_cleared else service.describe_work(db, asset.state, service.asset_job_id(asset))
        )

    if original_bytes is None:
        original_bytes = service.get_size(db, probe.content_id)

    size_bytes = original_bytes if version.is_original else None

    if asset is not None and state == "ready":
        size_bytes = asset.size_bytes

    return PlaybackVersion(
        kind="original" if version.is_original else "preview",
        audio_track=version.audio_track,
        picture=version.picture,
        sound=version.sound,
        height=None if version.picture == "unchanged" else min(playback.CONVERTED_HEIGHT, probe.height or 0),
        state=state,
        preview_id=None if asset is None else asset.id,
        job_id=None if asset is None else service.asset_job_id(asset),
        size_bytes=size_bytes,
        estimated_bytes=playback.estimate_size(
            version, original_bytes=original_bytes, duration_ms=probe.duration_ms
        ),
        is_outdated=asset is not None and state == "ready" and service.is_preview_outdated(db, probe, asset),
        covers_until_ms=(asset.detail or {}).get("covers_until_ms") if asset else None,
        gaps=[
            PreviewGap.model_validate(gap) for gap in ((asset.detail or {}).get("gaps", []) if asset else [])
        ],
    )


def _thumbnail_state(db: Session, content_id: UUID) -> WorkState:
    for asset in service.get_assets(db, content_id, "thumbnail"):
        if asset.config_key == pictures.THUMBNAIL_KEY:
            return service.describe_work(db, asset.state, service.asset_job_id(asset))

    return "not_made"


def _seek_sheet(
    db: Session, plan: pictures.SheetPlan, index: int, asset: DerivedAsset, spans: list[Span]
) -> SeekSheet:
    detail = asset.detail or {}

    return SeekSheet(
        index=index,
        state=service.describe_work(db, asset.state, service.asset_job_id(asset)),
        columns=pictures.SHEET_COLUMNS,
        frame_width=detail.get("frame_width"),
        frame_height=detail.get("frame_height"),
        # A later check can find damage that was not known when the sheet was made. A picture that is held
        # for long appears before the place it is shown for, so both count.
        frames=[
            None if at_ms is None or is_failed_at(spans, at_ms) or is_failed_at(spans, position_ms) else at_ms
            for position_ms, at_ms in zip(plan.sheet(index), detail.get("frames", []), strict=False)
        ],
    )


def _saved_picture(db: Session, frame: SavedFrame) -> SavedPicture:
    return SavedPicture(
        id=frame.id,
        content_id=frame.content_id,
        at_ms=frame.at_ms,
        frame_ms=frame.frame_ms,
        kept=frame.kept,
        state=service.describe_work(db, frame.state, frame.job_id),
        job_id=frame.job_id,
        error_code=frame.error_code,
        width=frame.width,
        height=frame.height,
        size_bytes=frame.size_bytes,
        created_at=frame.created_at,
    )


# ---------------------------------------------------------------- sending files


def _send_picture(
    request: Request, db: Session, content_id: UUID, kind: Literal["thumbnail", "seek_sheet"], config_key: str
) -> Response:
    probe = service.get_probe(db, content_id)

    for asset in service.get_assets(db, content_id, kind):
        file = service.asset_file(asset) if asset.config_key == config_key else None

        if file is not None:
            return _send_own_file(
                request, file, asset.mime_type or pictures.PICTURE_MIME_TYPE, cache_control=PICTURE_CACHE
            )

    if probe.state in ("ok", "partial"):
        service.refresh_pictures(db, probe)
        # The error below would roll the request back, and with it the work that was just queued.
        db.commit()

    raise NotFound("This picture is not made yet.", code="picture_not_ready")


def _send_own_file(
    request: Request,
    path: Path,
    mime_type: str,
    *,
    download_name: str | None = None,
    cache_control: str = "private, no-cache",
) -> Response:
    try:
        file = path.open("rb")
    except OSError as error:
        raise AppError("The app could not read its own file.", code="store_unreadable") from error

    description = FileToSend(
        size_bytes=path.stat().st_size,
        # Every made file has a name of its own that is never used again.
        etag=path.stem,
        modified_at=None,
        mime_type=mime_type,
        download_name=download_name,
        cache_control=cache_control,
    )

    return send_file(request, file, description)


def _ensure_same_file(handle: ContentHandle) -> None:
    """Between the check and the opening, another file may have taken this path."""
    try:
        facts = handle.source.stat(handle.relative_path)
    except FileSourceError as error:
        raise service.unavailable_error(REASON_BY_FILE_ERROR[error.code]) from error

    if facts != handle.facts:
        raise service.unavailable_error("changed")
