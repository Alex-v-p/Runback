"""The background work on videos. Each function may run again after a crash with the same result.

Nothing decodes a whole recording by itself. A new video gets a probe, a short check at the start and
near the end, and its pictures. Only a failed ending or the owner starts the full check.
"""

import math
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import asdict, dataclass, field, replace
from datetime import timedelta
from pathlib import Path
from uuid import UUID

from sqlalchemy import select

from runback.activity import service as activity
from runback.core import clock
from runback.core.config import get_settings
from runback.core.db import Json
from runback.jobs.contracts import JobContext, PermanentJobError, RetryableJobError
from runback.jobs.models import Job
from runback.media import pictures, playback, service, store
from runback.media.checking import PartChecker, read_directly
from runback.media.contracts import (
    FrameImage,
    MediaToolError,
    MediaTools,
    PreviewPlan,
    ProbeResult,
    VideoFile,
)
from runback.media.ffmpeg import FFmpegTools
from runback.media.models import AssetKind, DerivedAsset, MediaProbe, SavedFrame
from runback.media.ranges import (
    END_CHECK,
    FULL_CHECK,
    START_CHECK,
    Span,
    Step,
    conclude,
    failures_to_leave_out,
    fill_gaps,
    first_failure_ms,
    is_failed_at,
    with_margin,
)
from runback.media.service import AssetPayload, ContentPayload, FramePayload, OpenVideo
from runback.sources.contracts import ContentHandle, ContentUnavailable, FileSourceError
from runback.sources.service import open_content

SHORT_CHECK_MS = 3000
FULL_CHECK_PART_MS = 60_000
# The picture mostly comes back soon, and there can be hundreds of gaps.
FIRST_GAP_PART_MS = 2000

RETRY_WHEN_AWAY = timedelta(minutes=10)
RETRY_WHEN_FULL = timedelta(hours=1)
RETRY_WHEN_SLOW = timedelta(minutes=10)

# What a probe says about a file that FFprobe could not make a video of.
NOT_A_VIDEO_CODES = ("not_a_video", "no_video_stream")
# How much of each end of a file is read directly before believing that. An index at the end of a long
# recording can be tens of megabytes.
PROBE_READ_BYTES = 64 * 1024**2

# A made version may differ this much in length from what was asked.
LENGTH_TOLERANCE_MS = 1000
# An estimated size can be this far off before making the version is stopped.
SIZE_MARGIN = 2
SIZE_MARGIN_BYTES = 64 * 1024**2

# So many frames in a row that take too long mean that the file or its share is stuck.
MAX_TIMEOUTS_IN_A_ROW = 3

LEFTOVER_AGE = timedelta(days=1)


@dataclass(frozen=True)
class Stage:
    stage: str
    seconds: float
    # Of the recording only, not of the app's own files.
    bytes_read: int


@dataclass
class Work:
    """One opened recording and what this job did with it."""

    handle: ContentHandle
    path: Path
    tools: MediaTools
    check_stop: Callable[[], None]
    stages: list[Stage] = field(default_factory=list)
    _read_directly: int = 0

    @property
    def bytes_read(self) -> int:
        return self.tools.bytes_read + self._read_directly

    def checker(self, video: VideoFile, duration_ms: int | None) -> PartChecker:
        return PartChecker(self.tools, video, self.handle.facts.size_bytes, duration_ms, self.read_bytes)

    def read_bytes(self, start: int, end: int) -> None:
        self._read_directly += read_directly(self.handle, start, end, self.check_stop)

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        started = time.monotonic()
        read_before = self.bytes_read

        try:
            yield
        finally:
            seconds = round(time.monotonic() - started, 3)
            self.stages.append(Stage(name, seconds, self.bytes_read - read_before))

    def result(self, **values: object) -> Json:
        return {**values, "stages": [asdict(stage) for stage in self.stages]}


@contextmanager
def _open_work(context: JobContext, content_id: UUID) -> Iterator[Work]:
    """The recording, with every failure that is not about its content turned into "try again later"."""
    try:
        with context.db() as db:
            handle = open_content(db, content_id)

        yield Work(handle, handle.local_path(), make_tools(context), context.check_stop)
    except ContentUnavailable as problem:
        raise _source_away(f"source_{problem.reason}") from problem
    except FileSourceError as problem:
        raise _source_away(f"source_{problem.code}") from problem
    except MediaToolError as problem:
        if problem.code == "source_unreadable":
            raise _source_away(problem.code) from problem

        if problem.code == "no_space":
            raise RetryableJobError(problem.code, problem.detail, RETRY_WHEN_FULL) from problem

        raise PermanentJobError(problem.code, problem.detail) from problem


def make_tools(context: JobContext) -> MediaTools:
    return FFmpegTools(context.scratch_dir, context.check_stop)


def _source_away(code: str) -> RetryableJobError:
    return RetryableJobError(code, "The file could not be read. Its source may be offline.", RETRY_WHEN_AWAY)


def _ensure_unchanged(work: Work) -> None:
    """Results about bytes that were replaced meanwhile must not be saved under the old content."""
    facts = work.handle.source.stat(work.handle.relative_path)
    expected = work.handle.facts

    if (facts.size_bytes, facts.modified_at) != (expected.size_bytes, expected.modified_at):
        raise RetryableJobError("source_changed", "The file changed while it was read.", RETRY_WHEN_AWAY)


# ---------------------------------------------------------------- probe and short checks


def check_video(context: JobContext, payload: ContentPayload) -> Json:
    content_id = payload.content_id

    with context.db() as db:
        saved = service.get_probe(db, content_id)

        if saved.state in ("ok", "partial"):
            service.refresh_pictures(db, saved)
            return {"already_done": True}

    with _open_work(context, content_id) as work:
        try:
            if work.handle.facts.size_bytes == 0:
                raise MediaToolError("not_a_video", "This file is empty.")

            with work.stage("probe"):
                probe = _probe(work)

            context.check_stop()
            checker = work.checker(_video_file(probe, work.path), probe.duration_ms)
            spans = _short_checks(checker, work.stage)
            _ensure_unchanged(work)
        except MediaToolError as problem:
            # A share that stalls looks the same as a file that keeps the tools busy, and a full
            # machine the same as a file that needs too much memory.
            if problem.code in ("tool_timeout", "tool_stopped") and not _is_last_attempt(context):
                raise RetryableJobError(problem.code, problem.detail, RETRY_WHEN_SLOW) from problem

            if problem.code == "tool_stopped":
                # The file's own answer only when the source gives its bytes.
                _read_both_ends(work)
                problem = MediaToolError("tool_failed", "The app could not read this file as a video.")

            if problem.code not in ("source_unreadable", "no_space"):
                _ensure_unchanged(work)
                _save_failed_probe(context, content_id, problem)

            raise problem

        with context.db() as db:
            row = service.get_probe(db, content_id)
            _save_probe(row, probe)
            _mark_damage(row, spans)
            service.replace_spans(db, content_id, spans)
            source_id = work.handle.entry.source_id

            if row.state == "partial":
                service.queue_full_check(db, row, source_id)
            else:
                service.refresh_pictures(db, row, source_id)

            service.announce_video_checked(db)

        return work.result(damaged=first_failure_ms(spans) is not None)


def _probe(work: Work) -> ProbeResult:
    """Says that a file holds no video only when that is so twice and its ends can be read.

    FFprobe can keep a failed read to itself, above all when the index is at the end of the file, and
    then says the same as for a file that is not a video.
    """
    try:
        return work.tools.probe(work.path)
    except MediaToolError as problem:
        if problem.code not in NOT_A_VIDEO_CODES:
            raise

        first = problem

    _read_both_ends(work)

    try:
        work.tools.probe(work.path)
    except MediaToolError as second:
        if second.code == first.code:
            raise first from second

    # Two answers about the same bytes: neither is taken.
    raise MediaToolError("source_unreadable", "The file could not be read. Its source may be offline.")


def _read_both_ends(work: Work) -> None:
    """Raises `source_unreadable` when the start or the end of the file cannot be read."""
    size_bytes = work.handle.facts.size_bytes
    work.read_bytes(0, min(size_bytes, PROBE_READ_BYTES))
    work.read_bytes(max(size_bytes - PROBE_READ_BYTES, 0), size_bytes)


def _is_last_attempt(context: JobContext) -> bool:
    with context.db() as db:
        job = db.get_one(Job, context.job_id)

        return job.attempts >= job.max_attempts


def _short_checks(checker: PartChecker, stage: Callable[[str], AbstractContextManager[None]]) -> list[Span]:
    duration_ms = checker.duration_ms

    if duration_ms is not None and duration_ms <= 2 * SHORT_CHECK_MS:
        checks = [(START_CHECK, 0, duration_ms, True)]
    else:
        checks = [(START_CHECK, 0, SHORT_CHECK_MS, False)]

        if duration_ms is not None:
            checks.append((END_CHECK, duration_ms - SHORT_CHECK_MS, duration_ms, True))

    spans: list[Span] = []

    for method, start_ms, end_ms, reaches_end in checks:
        try:
            with stage(method):
                steps = checker.check(start_ms, end_ms).steps
        except MediaToolError as problem:
            # Without an index, jumping to the end means reading everything. Then it is not known.
            if problem.code == "tool_timeout":
                continue

            raise

        spans += conclude(steps, method=method, reaches_end=reaches_end)

    return fill_gaps(with_margin(spans), duration_ms)


def _save_failed_probe(context: JobContext, content_id: UUID, problem: MediaToolError) -> None:
    with context.db() as db:
        row = service.get_probe(db, content_id)
        row.state = "failed"
        row.error_code = problem.code
        row.error_detail = problem.detail
        row.probed_at = clock.now()


def _save_probe(row: MediaProbe, probe: ProbeResult) -> None:
    row.container = probe.container
    row.duration_ms = probe.duration_ms
    row.duration_source = probe.duration_source
    row.start_offset_ms = probe.start_offset_ms
    row.width = probe.width
    row.height = probe.height
    row.rotation = probe.rotation
    row.frame_rate = probe.frame_rate
    row.variable_frame_rate = probe.variable_frame_rate
    row.video_codec = probe.video_codec
    row.audio_track_count = probe.audio_track_count
    row.streams = probe.streams
    row.chapters = [asdict(chapter) for chapter in probe.chapters]
    row.tags = probe.tags
    row.tool_version = probe.tool_version
    row.probed_at = clock.now()


def _mark_damage(row: MediaProbe, spans: list[Span]) -> None:
    is_damaged = first_failure_ms(spans) is not None

    row.state = "partial" if is_damaged else "ok"
    row.error_code = "damaged" if is_damaged else None
    row.error_detail = "Part of this video cannot be read." if is_damaged else None


def _video_file(probe: ProbeResult, path: Path) -> VideoFile:
    picture = playback.picture_stream([playback.Stream.model_validate(stream) for stream in probe.streams])
    assert picture is not None, "a probe without a picture fails"

    return VideoFile(path, probe.start_offset_ms, picture.index, probe.frame_rate)


# ---------------------------------------------------------------- full check


def check_everything(context: JobContext, payload: ContentPayload) -> Json:
    content_id = payload.content_id

    with context.db() as db:
        probe = service.get_probe(db, content_id)

    with _open_work(context, content_id) as work:
        checker = work.checker(service.video_file(probe, work.path), probe.duration_ms)

        with work.stage(FULL_CHECK):
            steps = _decode_everything(context, checker)

        _ensure_unchanged(work)
        reaches_end = probe.duration_ms is not None
        spans = with_margin(conclude(steps, method=FULL_CHECK, reaches_end=reaches_end))
        spans = fill_gaps(spans, probe.duration_ms)

        with context.db() as db:
            row = service.get_probe(db, content_id)
            _mark_damage(row, spans)
            row.full_checked_at = clock.now()
            service.replace_spans(db, content_id, spans)
            service.refresh_pictures(db, row, work.handle.entry.source_id)

        return work.result(damaged=first_failure_ms(spans) is not None)


def _decode_everything(context: JobContext, checker: PartChecker) -> list[Step]:
    duration_ms = checker.duration_ms
    saved = context.load_checkpoint("steps") or {"position_ms": 0, "steps": []}
    position_ms: int = saved["position_ms"]
    steps = [Step(**step) for step in saved["steps"]]

    while duration_ms is None or position_ms < duration_ms:
        context.check_stop()
        context.progress(position_ms, duration_ms, unit="ms", stage=FULL_CHECK)

        end_ms = position_ms + FULL_CHECK_PART_MS

        if duration_ms is not None:
            end_ms = min(end_ms, duration_ms)

        part = checker.check(position_ms, end_ms)

        # The length is unknown, and nothing comes any more: this was the end.
        if duration_ms is None and part.is_empty:
            break

        steps += part.steps
        position_ms = end_ms
        checkpoint = {"position_ms": position_ms, "steps": [asdict(step) for step in steps]}
        context.checkpoint("steps", checkpoint)

    while duration_ms is None and len(steps) > 1 and steps[-1].outcome == "silent":
        steps.pop()

    return steps


# ---------------------------------------------------------------- thumbnail and seek sheets


def make_pictures(context: JobContext, payload: ContentPayload) -> Json:
    content_id = payload.content_id

    with _open_work(context, content_id) as work:
        with context.db() as db:
            video = service.open_video(db, content_id)

        plan = pictures.plan_sheets(video.duration_ms)
        maker = PictureMaker(context, work, video)
        total = 1 + plan.sheet_count
        too_slow: RetryableJobError | None = None

        if not _is_made(context, content_id, "thumbnail", pictures.THUMBNAIL_KEY):
            context.progress(0, total, unit="pictures", stage="thumbnail")

            with work.stage("thumbnail"):
                maker.make_thumbnail(content_id)

        for index in range(plan.sheet_count):
            if _is_made(context, content_id, "seek_sheet", pictures.sheet_key(index)):
                continue

            context.progress(1 + index, total, unit="pictures", stage="seek_sheets")

            try:
                with work.stage("seek_sheets"):
                    maker.make_sheet(content_id, plan, index)
            except RetryableJobError as problem:
                if problem.code != "tool_timeout":
                    raise

                # One slow place must not cost the owner the other sheets. Those are kept.
                too_slow = problem

        if too_slow is not None:
            raise too_slow

        return work.result(frames=len(plan.positions_ms))


@dataclass(frozen=True)
class HeldPicture:
    """A picture that is on screen for longer than one place of a sheet."""

    path: Path
    at_ms: int
    until_ms: int


class PictureMaker:
    def __init__(self, context: JobContext, work: Work, video: OpenVideo) -> None:
        self._context = context
        self._work = work
        self._video = video
        self._timeouts = 0
        # Whether a try for the current place of a sheet took too long.
        self._place_timed_out = False
        self._held: HeldPicture | None = None

    def make_thumbnail(self, content_id: UUID) -> None:
        readable_ms = first_failure_ms(self._video.spans) or self._video.duration_ms or 0
        frames: list[Path] = []

        for share in pictures.THUMBNAIL_MOMENTS:
            at_ms = round(readable_ms * share)
            width = pictures.THUMBNAIL_WIDTH
            found = self._frame(at_ms, width=width) or self._picture_on_screen(at_ms, width=width)

            if found is not None:
                frames.append(found[0])

            if readable_ms == 0:
                break

        if not frames:
            _fail_asset(self._context, content_id, "thumbnail", pictures.THUMBNAIL_KEY, "no_frame")
            return

        output = self._context.scratch_dir / "thumbnail.jpg"
        size = pictures.save_as_jpeg(pictures.most_detailed(frames), output)
        self._save(content_id, "thumbnail", pictures.THUMBNAIL_KEY, output, size, {})
        self._remove(frames)

    def make_sheet(self, content_id: UUID, plan: pictures.SheetPlan, index: int) -> None:
        # Its file was removed with those of the previous sheet.
        self._held = None
        self._timeouts = 0
        frames = [self._settled_frame(position_ms, plan.interval_ms) for position_ms in plan.sheet(index)]
        output = self._context.scratch_dir / "sheet.jpg"
        frame_size = pictures.compose_sheet([frame and frame[0] for frame in frames], output)
        detail: Json = {
            "first_ms": plan.sheet(index)[0],
            # When each picture appears, None where the video is damaged.
            "frames": [frame and frame[1] for frame in frames],
        }

        if frame_size is None:
            _fail_asset(
                self._context, content_id, "seek_sheet", pictures.sheet_key(index), "no_frame", detail
            )
            return

        width, height = frame_size
        detail |= {"frame_width": width, "frame_height": height}
        columns = min(len(frames), pictures.SHEET_COLUMNS)
        rows = math.ceil(len(frames) / pictures.SHEET_COLUMNS)
        size = (width * columns, height * rows)
        self._save(content_id, "seek_sheet", pictures.sheet_key(index), output, size, detail)
        self._remove([frame[0] for frame in frames if frame is not None])

    def _settled_frame(self, at_ms: int, interval_ms: int) -> tuple[Path, int] | None:
        """None only for damage. A sheet is made once, so a share that stalled must not end up in it."""
        self._place_timed_out = False

        try:
            frame = self._sheet_frame(at_ms, interval_ms)
        except MediaToolError as problem:
            # All the ways to find a picture for this one place took too long.
            if problem.code != "tool_timeout":
                raise

            frame = None

        if frame is None and self._place_timed_out:
            raise RetryableJobError(
                "tool_timeout", "Making the preview pictures took too long.", RETRY_WHEN_SLOW
            )

        return frame

    def _sheet_frame(self, at_ms: int, interval_ms: int) -> tuple[Path, int] | None:
        """In a long video a frame that is cheap to read will do, unless it is from another moment."""
        if is_failed_at(self._video.spans, at_ms):
            return None

        if self._held is not None and self._held.at_ms <= at_ms < self._held.until_ms:
            return self._held.path, self._held.at_ms

        if (self._video.duration_ms or 0) > pictures.EXACT_FRAMES_UP_TO_MS:
            found = self._frame(at_ms, width=pictures.FRAME_WIDTH, keyframe=True)

            if found is not None and abs(found[1] - at_ms) <= interval_ms / 2:
                return found

        found = self._frame(at_ms, width=pictures.FRAME_WIDTH)

        if found is not None and abs(found[1] - at_ms) <= interval_ms:
            return found

        # The next picture is too far away: this one is held on screen, or the video is damaged here.
        return self._held_picture(at_ms, next_ms=None if found is None else found[1])

    def _held_picture(self, at_ms: int, *, next_ms: int | None) -> tuple[Path, int] | None:
        """`next_ms`: when the next picture appears, None when there is none."""
        until_ms = self._video.duration_ms if next_ms is None else next_ms
        damage_ms = first_failure_ms(span for span in self._video.spans if span.start_ms > at_ms)
        until_ms = min(end for end in (until_ms, damage_ms) if end is not None)

        # When nothing changes until just before that, all places in between show this picture.
        last_moment_ms = until_ms - 1 - service.ROUNDING_MS

        if last_moment_ms > at_ms:
            found = self._picture_on_screen(last_moment_ms, width=pictures.FRAME_WIDTH)

            if found is not None and found[1] <= at_ms:
                self._held = HeldPicture(*found, until_ms=until_ms)
                return found

        return self._picture_on_screen(at_ms, width=pictures.FRAME_WIDTH)

    def _frame(self, at_ms: int, *, width: int, keyframe: bool = False) -> tuple[Path, int] | None:
        """The first picture from this moment on, and its real time."""
        if is_failed_at(self._video.spans, at_ms):
            return None

        output = self._context.scratch_dir / f"frame-{at_ms}.png"

        return self._try(
            lambda: self._work.tools.extract_frame(
                self._video.file, at_ms, output, max_width=width, keyframe=keyframe
            )
        )

    def _picture_on_screen(self, at_ms: int, *, width: int) -> tuple[Path, int] | None:
        """Slower than `_frame`, but finds a picture that appeared long before."""
        output = self._context.scratch_dir / f"held-{at_ms}.png"

        return self._try(
            lambda: service.extract_frame(
                self._video,
                at_ms,
                output,
                scratch_dir=self._context.scratch_dir,
                max_width=width,
                check_stop=self._context.check_stop,
                tools=self._work.tools,
                read_bytes=self._work.read_bytes,
            )
        )

    def _try(self, extract: Callable[[], FrameImage]) -> tuple[Path, int] | None:
        """None when there is no picture because of damage or because it took too long, never a guess."""
        self._context.check_stop()

        try:
            frame = extract()
        except MediaToolError as problem:
            if problem.code == "tool_timeout":
                self._timeouts += 1
                self._place_timed_out = True

            if problem.code in ("no_frame", "tool_timeout") and self._timeouts < MAX_TIMEOUTS_IN_A_ROW:
                return None

            raise

        self._timeouts = 0

        return None if is_failed_at(self._video.spans, frame.at_ms) else (frame.path, frame.at_ms)

    def _save(
        self,
        content_id: UUID,
        kind: AssetKind,
        config_key: str,
        output: Path,
        size: tuple[int, int],
        detail: Json,
    ) -> None:
        _ensure_unchanged(self._work)
        _save_asset(
            self._context,
            content_id,
            kind,
            config_key,
            output,
            mime_type=pictures.PICTURE_MIME_TYPE,
            size=size,
            detail=detail,
        )

    @staticmethod
    def _remove(frames: list[Path]) -> None:
        for frame in frames:
            frame.unlink(missing_ok=True)


# ---------------------------------------------------------------- versions for the browser


def make_preview(context: JobContext, payload: AssetPayload) -> Json:
    with context.db() as db:
        asset = db.get_one(DerivedAsset, payload.asset_id)
        probe = service.get_probe(db, asset.content_id)
        spans = service.get_spans(db, asset.content_id)

        is_made = service.asset_file(asset) is not None

        if is_made and not service.is_preview_outdated(db, probe, asset):
            return {"already_done": True}

    request = {key: (asset.detail or {}).get(key) for key in ("audio_track", "convert_picture", "job_id")}
    version = service.choose_version(
        probe, request["audio_track"], convert_picture=bool(request["convert_picture"])
    )

    # Damage is left out rather than filled with guesses. All other footage keeps its time.
    end_ms, left_out = failures_to_leave_out(spans, probe.duration_ms)
    expected_ms = probe.duration_ms if end_ms is None else end_ms

    with _open_work(context, asset.content_id) as work:
        try:
            if end_ms == 0:
                raise MediaToolError("tool_failed", "No part of this video can be read.")

            output = context.scratch_dir / "preview.mp4"
            plan = PreviewPlan(
                convert_to_height=None if version.picture == "unchanged" else playback.CONVERTED_HEIGHT,
                audio_stream=version.audio_track,
                convert_audio=version.sound == "converted",
                end_ms=end_ms,
                left_out=left_out,
            )
            needed_bytes = playback.estimate_size(
                version, original_bytes=work.handle.facts.size_bytes, duration_ms=expected_ms
            )
            store.ensure_space(context.scratch_dir, needed_bytes or 0)
            context.progress(0, None, unit="files", stage="preview")

            with work.stage("preview"):
                video = replace(service.video_file(probe, work.path), audio_stream=version.audio_track)
                _make_limited_preview(
                    work, video, output, plan, expected_ms=expected_ms, estimated_bytes=needed_bytes
                )

            made_tools = make_tools(context)
            made = made_tools.probe(output)
            gaps = _find_gaps(
                made_tools, _video_file(made, output), made.duration_ms or 0, expected_ms, left_out
            )
            _validate_preview(made_tools, made, output)
            source = work.checker(video, probe.duration_ms)
            _ensure_complete(context, source, probe, made, expected_ms, gaps)
            _ensure_unchanged(work)
        except MediaToolError as problem:
            # An outdated version is better than none.
            if problem.code not in ("source_unreadable", "no_space") and not is_made:
                _fail_preview(context, asset.id, problem.code, request)

            raise

        _save_preview(
            context,
            asset.id,
            asset.content_id,
            output,
            size=(made.width or 0, made.height or 0),
            detail={
                **request,
                "duration_ms": made.duration_ms,
                "covers_until_ms": end_ms,
                "left_out": [list(damage) for damage in left_out],
                "gaps": gaps,
            },
        )

        return work.result(size_bytes=output.stat().st_size)


def _preview_timeout(duration_ms: int | None) -> float:
    # Converting may be slower than playing. Without a known length: a day.
    return 24 * 3600 if duration_ms is None else 600 + duration_ms / 1000 * 10


def _make_limited_preview(
    work: Work,
    video: VideoFile,
    output: Path,
    plan: PreviewPlan,
    *,
    expected_ms: int | None,
    estimated_bytes: int | None,
) -> None:
    """A version that grows without end must not fill the disk, which the database may share."""
    free_bytes = store.free_bytes(output.parent)
    limit = free_bytes

    if estimated_bytes is not None:
        limit = min(estimated_bytes * SIZE_MARGIN + SIZE_MARGIN_BYTES, free_bytes)

    try:
        work.tools.make_preview(
            video, output, plan, timeout=_preview_timeout(expected_ms), max_output_bytes=limit
        )
    except MediaToolError as problem:
        if problem.code == "output_too_large" and limit == free_bytes:
            raise store.no_space() from problem

        raise


def _find_gaps(
    tools: MediaTools,
    made: VideoFile,
    made_ms: int,
    expected_ms: int | None,
    left_out: Sequence[tuple[int, int]],
) -> list[Json]:
    """Where the version has no picture of its own.

    That can be longer than the damage: an unchanged picture only comes back at the next one that needs
    no earlier one.
    """
    gaps: list[Json] = []

    for start_ms, damaged_until_ms in left_out:
        if gaps and start_ms <= gaps[-1]["end_ms"]:
            # The picture was not back yet when the next damage began.
            start_ms = gaps.pop()["start_ms"]

        position_ms = damaged_until_ms
        part_ms = FIRST_GAP_PART_MS
        back_at_ms: float | None = None

        while back_at_ms is None and position_ms < made_ms:
            part = tools.decode(made, position_ms, position_ms + part_ms)
            back_at_ms = part.video[0].start_ms if part.video else None
            position_ms += part_ms
            part_ms = FULL_CHECK_PART_MS

        if back_at_ms is None:
            back_at_ms = max(expected_ms or made_ms, damaged_until_ms)

        gaps.append({"start_ms": start_ms, "end_ms": round(back_at_ms)})

    return gaps


def _validate_preview(tools: MediaTools, made: ProbeResult, output: Path) -> None:
    """The result must play at both ends before anyone gets to see it."""
    checker = PartChecker(
        tools,
        _video_file(made, output),
        output.stat().st_size,
        made.duration_ms or 0,
        # The app's own disk: an error there would show up in the tools' next step.
        read_bytes=lambda _start, _end: None,
    )

    if first_failure_ms(_short_checks(checker, lambda _name: nullcontext())) is not None:
        raise MediaToolError("tool_failed", "The version for the browser came out damaged.")


def _ensure_complete(
    context: JobContext,
    source: PartChecker,
    probe: MediaProbe,
    made: ProbeResult,
    expected_ms: int | None,
    gaps: list[Json],
) -> None:
    if expected_ms is None:
        return

    # Compare like with like: the length of a whole file is that of its longest track.
    is_whole_file = probe.duration_source == "container"
    made_ms = (made.file_duration_ms if is_whole_file else made.duration_ms) or 0

    if made_ms > expected_ms + max(LENGTH_TOLERANCE_MS, expected_ms // 100):
        raise MediaToolError("tool_failed", "The version for the browser came out too long.")

    # A share of the length would be minutes of a long recording, so less than expected is looked into.
    if made_ms >= expected_ms - LENGTH_TOLERANCE_MS:
        return

    if gaps and gaps[-1]["end_ms"] >= expected_ms:
        return

    # The longest track may be one that this version leaves out, such as other sound.
    missing_from_ms = made_ms + LENGTH_TOLERANCE_MS
    missing_until_ms = min(missing_from_ms + FULL_CHECK_PART_MS, expected_ms)

    # Doubted whatever it shows, so this also reads the bytes directly: `source_unreadable` when that fails.
    missing = source.decode(missing_from_ms, missing_until_ms, lambda _part: True)

    if not missing.video and not missing.audio:
        return

    # The tool stopped early and reported success. That can come from a read that failed only then, so it
    # is tried again. From a file that can be read, the same result every time is about the version.
    detail = "The version for the browser came out shorter than the recording."

    if _is_last_attempt(context):
        raise MediaToolError("tool_failed", detail)

    raise RetryableJobError("tool_failed", detail, RETRY_WHEN_SLOW)


# ---------------------------------------------------------------- saved frames


def save_frame(context: JobContext, payload: FramePayload) -> Json:
    with context.db() as db:
        frame = db.get_one(SavedFrame, payload.frame_id)

    root = service.frame_root(frame)

    if frame.state == "ready" and store.find_file(root, frame.relative_path) is not None:
        return {"already_done": True}

    with _open_work(context, frame.content_id) as work:
        try:
            with context.db() as db:
                video = service.open_video(db, frame.content_id)

            output = context.scratch_dir / "frame.png"

            with work.stage("frame"):
                image = service.extract_frame(
                    video,
                    frame.at_ms,
                    output,
                    scratch_dir=context.scratch_dir,
                    check_stop=context.check_stop,
                    tools=work.tools,
                    read_bytes=work.read_bytes,
                )

            _ensure_unchanged(work)
        except MediaToolError as problem:
            if problem.code not in ("source_unreadable", "no_space"):
                _fail_frame(context, frame.id, problem)

            raise

        relative_path = store.promote(output, root, f"frames/{frame.content_id}", str(frame.id))

        with context.db() as db:
            row = db.get_one(SavedFrame, frame.id)
            row.state = "ready"
            row.frame_ms = image.at_ms
            row.relative_path = relative_path
            row.mime_type = "image/png"
            row.size_bytes = output.stat().st_size
            row.width = image.width
            row.height = image.height
            activity.record(
                db,
                actor=activity.OWNER,
                action="media.frame_saved" if row.kept else "media.frame_downloaded",
                target_type="saved_frame",
                target_id=row.id,
                target_label=work.handle.entry.name,
                summary="Saved a picture from a video" if row.kept else "Made a picture to download",
                changes={"content_id": row.content_id, "at_ms": row.at_ms, "frame_ms": row.frame_ms},
                source=service.ACTIVITY_SOURCE,
                idempotency_key=f"saved-frame:{row.id}",
            )

        # Nothing by itself removes a saved picture, also one that the records do not know.
        if not frame.kept:
            store.remove_older_versions(root, relative_path)

        return work.result(frame_ms=image.at_ms)


def _fail_frame(context: JobContext, frame_id: UUID, problem: MediaToolError) -> None:
    with context.db() as db:
        row = db.get_one(SavedFrame, frame_id)
        row.state = "failed"
        row.error_code = problem.code


def retry_stuck_checks(context: JobContext, _payload: object) -> Json:
    """A scan announces a file only once, so a check that a slow or absent share stopped is tried here."""
    with context.db() as db:
        content_ids = service.list_stuck_checks(db)

    retried = 0

    for content_id in content_ids:
        context.check_stop()

        with context.db() as db:
            retried += service.retry_stuck_check(db, content_id)

    return {"retried": retried}


def clean_cache(context: JobContext, _payload: object) -> Json:
    """Removes downloaded pictures that are past their time, and what killed jobs left half-copied."""
    settings = get_settings()

    with context.db() as db:
        expired = list(
            db.scalars(select(SavedFrame).where(~SavedFrame.kept, SavedFrame.expires_at < clock.now()))
        )

        for frame in expired:
            db.delete(frame)

    for frame in expired:
        file = store.find_file(settings.cache_dir, frame.relative_path)

        if file is not None:
            file.unlink(missing_ok=True)

    oldest = (clock.now() - LEFTOVER_AGE).timestamp()

    for folder in (
        settings.derived_dir / "media",
        settings.cache_dir / "frames",
        settings.saved_dir / "frames",
    ):
        for leftover in folder.rglob(f"*{store.PARTIAL_SUFFIX}"):
            if leftover.stat().st_mtime < oldest:
                leftover.unlink(missing_ok=True)

    return {"removed_frames": len(expired)}


# ---------------------------------------------------------------- saving assets


def _is_made(context: JobContext, content_id: UUID, kind: AssetKind, config_key: str) -> bool:
    with context.db() as db:
        return service.asset_file(service.lock_asset(db, content_id, kind, config_key)) is not None


def _save_asset(
    context: JobContext,
    content_id: UUID,
    kind: AssetKind,
    config_key: str,
    output: Path,
    *,
    mime_type: str,
    size: tuple[int, int],
    detail: Json,
) -> None:
    root = store.store_root("derived")
    relative_path = store.promote(output, root, f"media/{content_id}/{kind}", config_key)

    with context.db() as db:
        asset = service.lock_asset(db, content_id, kind, config_key)
        replaced = store.find_file(store.store_root(asset.store), asset.relative_path)
        is_as_good = _holds_as_much(asset, size, detail)
        _mark_ready(asset, relative_path, output, mime_type=mime_type, size=size, detail=detail)

    # ASSUMPTION(D2-96): until there is a test whether a file can still be made, an older one goes
    # only when the new one is ready and clearly as good. Files without a record stay.
    if replaced is not None and is_as_good:
        replaced.unlink(missing_ok=True)


def _holds_as_much(older: DerivedAsset, size: tuple[int, int], detail: Json) -> bool:
    """Whether a new picture is as large as the older one and shows every moment that one showed."""
    if (older.width, older.height) != size:
        return False

    if older.kind != "seek_sheet":
        return True

    older_detail = older.detail or {}
    older_frames = older_detail.get("frames")

    # Not known what it showed.
    if older_frames is None or older_detail.get("first_ms") != detail["first_ms"]:
        return False

    return len(older_frames) == len(detail["frames"]) and all(
        new is not None for old, new in zip(older_frames, detail["frames"], strict=True) if old is not None
    )


def _save_preview(
    context: JobContext,
    asset_id: UUID,
    content_id: UUID,
    output: Path,
    *,
    size: tuple[int, int],
    detail: Json,
) -> None:
    """By its id, in the record and in the file name: another preview can have the same key.

    The file it replaces stays: no preview is removed by itself.
    """
    root = store.store_root("derived")
    relative_path = store.promote(output, root, f"media/{content_id}/preview", str(asset_id))

    with context.db() as db:
        asset = service.lock_asset_by_id(db, asset_id)
        _mark_ready(asset, relative_path, output, mime_type="video/mp4", size=size, detail=detail)


def _mark_ready(
    asset: DerivedAsset,
    relative_path: str,
    output: Path,
    *,
    mime_type: str,
    size: tuple[int, int],
    detail: Json,
) -> None:
    asset.state = "ready"
    asset.store = "derived"
    asset.relative_path = relative_path
    asset.mime_type = mime_type
    asset.size_bytes = output.stat().st_size
    asset.width, asset.height = size
    asset.detail = detail
    asset.error_code = None
    asset.made_at = clock.now()


def _fail_asset(
    context: JobContext,
    content_id: UUID,
    kind: AssetKind,
    config_key: str,
    error_code: str,
    detail: Json | None = None,
) -> None:
    with context.db() as db:
        asset = service.lock_asset(db, content_id, kind, config_key)
        asset.state = "failed"
        asset.error_code = error_code
        asset.detail = detail


def _fail_preview(context: JobContext, asset_id: UUID, error_code: str, detail: Json) -> None:
    with context.db() as db:
        asset = service.lock_asset_by_id(db, asset_id)
        asset.state = "failed"
        asset.error_code = error_code
        asset.detail = detail
