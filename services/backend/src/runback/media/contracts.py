"""FFprobe and FFmpeg behind one interface. Inputs are read-only; outputs go to scratch space.

Positions are integer milliseconds from the start of the file's own timeline, which is also where a
browser starts counting; intervals are half-open.
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

from sqlalchemy.orm import Session

from runback.core.db import Json

# Called between units of work; it raises to stop the tool, like `JobContext.check_stop`.
StopCheck = Callable[[], None]

# Queues follow-up work in the caller's transaction; must be safe to repeat.
VideoCheckedListener = Callable[[Session], None]

DurationSource = Literal["video_stream", "container"]

ToolErrorCode = Literal[
    # The file could not be read right now. Says nothing about its content.
    "source_unreadable",
    "not_a_video",
    "no_video_stream",
    "no_frame",
    "tool_timeout",
    # Ended by a signal or short of memory, which the file itself can cause.
    "tool_stopped",
    "tool_failed",
    "output_too_large",
    "no_space",
]


class MediaToolError(Exception):
    """`detail` is an English sentence for the owner, without a path."""

    def __init__(self, code: ToolErrorCode, detail: str) -> None:
        super().__init__(f"{code}: {detail}")

        self.code: ToolErrorCode = code
        self.detail = detail


@dataclass(frozen=True)
class Chapter:
    start_ms: int
    end_ms: int
    title: str | None


@dataclass(frozen=True)
class ProbeResult:
    # A short name such as `mp4`, `webm` or `matroska`.
    container: str
    # As declared by the file, which proves nothing about a readable ending. May be unknown.
    duration_ms: int | None
    duration_source: DurationSource | None
    # Until the end of the longest track, which can go on after the last picture.
    file_duration_ms: int | None
    start_offset_ms: int
    # As stored; `rotation` (clockwise degrees) still has to be applied.
    width: int | None
    height: int | None
    rotation: int
    frame_rate: float | None
    variable_frame_rate: bool | None
    video_codec: str
    audio_track_count: int
    # The keys are those of `playback.Stream`.
    streams: list[dict[str, Any]]
    chapters: list[Chapter]
    tags: Json
    tool_version: str


@dataclass(frozen=True)
class VideoFile:
    """What a tool needs to know about a video that was probed before."""

    path: Path
    start_offset_ms: int
    # Index of the picture in the file: a cover image can come before it.
    video_stream: int
    frame_rate: float | None = None
    # Index of the sound track to decode; None takes the first one.
    audio_stream: int | None = None


@dataclass(frozen=True)
class DecodedFrame:
    start_ms: float
    # None when the file does not say how long the frame stays.
    duration_ms: float | None


@dataclass(frozen=True)
class DecodedPart:
    """What a strict decoder got out of a part of a file. A damaged frame is absent, never repaired."""

    video: tuple[DecodedFrame, ...]
    audio: tuple[DecodedFrame, ...]
    reported_errors: bool
    # The last picture before the part, which is still on screen when the part starts. None when the
    # tool did not come across one.
    held: DecodedFrame | None = None
    # When the container says that there is a picture, also where it could not be decoded.
    picture_times: tuple[float, ...] = ()
    # Whether `picture_times` is complete. Not when the container itself is damaged.
    knows_all_pictures: bool = False
    # Where the first and last piece that was read lie in the file.
    byte_range: tuple[int, int] | None = None


@dataclass(frozen=True)
class FrameImage:
    path: Path
    width: int
    height: int
    # When the picture appears in the file, which is rarely exactly the time that was asked for.
    at_ms: int


@dataclass(frozen=True)
class PreviewPlan:
    """How to make a version that browsers play."""

    # None keeps the picture as it is; a number converts it, at most this many lines high.
    convert_to_height: int | None
    # Index of the sound track in the file; None for a video without sound.
    audio_stream: int | None
    convert_audio: bool
    # Where to stop: nothing after it can be read.
    end_ms: int | None
    # Damaged ranges before that, as start and end. They are left out; the rest keeps its time.
    left_out: tuple[tuple[int, int], ...] = ()


class MediaTools(Protocol):
    @property
    def bytes_read(self) -> int:
        """How much of the recordings was read so far."""

    def probe(self, path: Path) -> ProbeResult: ...

    def decode(self, video: VideoFile, start_ms: int, end_ms: int) -> DecodedPart:
        """Strictly decodes the frames that start in the interval, sound included."""

    def extract_frame(
        self, video: VideoFile, at_ms: float, output: Path, *, max_width: int | None, keyframe: bool = False
    ) -> FrameImage:
        """A PNG of the first frame at or after `at_ms`; with `keyframe` a nearby one, which is cheaper."""

    def make_preview(
        self, video: VideoFile, output: Path, plan: PreviewPlan, *, timeout: float, max_output_bytes: int
    ) -> None:
        """Raises `output_too_large` when the output would become larger than `max_output_bytes`."""
