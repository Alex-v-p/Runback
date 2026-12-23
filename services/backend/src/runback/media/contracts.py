"""FFprobe and FFmpeg behind one interface. Inputs are read-only; outputs go to scratch space.

Times are integer milliseconds from the start of the file; intervals are half-open.
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

from runback.core.db import Json

# Called between units of work; it raises to stop the tool, like `JobContext.check_stop`.
StopCheck = Callable[[], None]


class MediaToolError(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")

        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class ProbeResult:
    container: str | None
    # As declared by the file, which proves nothing about a readable ending. May be unknown.
    duration_ms: int | None
    start_offset_ms: int
    width: int | None
    height: int | None
    rotation: int
    frame_rate: float | None
    variable_frame_rate: bool | None
    video_codec: str | None
    audio_track_count: int
    streams: list[dict[str, Any]]
    tags: Json
    tool_version: str


@dataclass(frozen=True)
class DecodeResult:
    state: Literal["readable", "failed"]
    # Up to where decoding worked; equal to the start when nothing could be decoded.
    readable_until_ms: int
    error_detail: str | None = None


@dataclass(frozen=True)
class ImageFile:
    path: Path
    width: int
    height: int


@dataclass(frozen=True)
class SeekSheet:
    """One image with a grid of frames, `interval_ms` apart, row by row."""

    path: Path
    interval_ms: int
    columns: int
    rows: int
    frame_count: int
    frame_width: int
    frame_height: int


class MediaTools(Protocol):
    def probe(self, path: Path) -> ProbeResult: ...

    def decode_range(self, path: Path, start_ms: int, end_ms: int) -> DecodeResult: ...

    def extract_frame(self, path: Path, at_ms: int, output: Path, *, max_width: int) -> ImageFile: ...

    def seek_sheet(
        self, path: Path, output: Path, *, duration_ms: int, interval_ms: int, columns: int, frame_width: int
    ) -> SeekSheet: ...

    def transcode_preview(
        self,
        path: Path,
        output: Path,
        *,
        max_height: int,
        audio_track: int | None = None,
        check_stop: StopCheck | None = None,
    ) -> None: ...
