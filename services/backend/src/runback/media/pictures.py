"""Thumbnails and seek sheets: which moments to show, and putting the frames together."""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageStat

PICTURES_VERSION = "v1"
PICTURE_MIME_TYPE = "image/jpeg"
JPEG_QUALITY = 80

THUMBNAIL_KEY = f"{PICTURES_VERSION}-640"
THUMBNAIL_WIDTH = 640
# A recording often starts with a dark or empty screen: several moments get a chance.
THUMBNAIL_MOMENTS = (0.1, 0.35, 0.6)

FRAME_WIDTH = 192
SHEET_COLUMNS = 10
SHEET_ROWS = 10
FRAMES_PER_SHEET = SHEET_COLUMNS * SHEET_ROWS
MAX_FRAMES = 240
SHORTEST_INTERVAL_MS = 500
SHORT_VIDEO_MS = 10_000

# In a longer video the frames are far apart, so the nearest one that is cheap to read will do.
EXACT_FRAMES_UP_TO_MS = 10 * 60 * 1000


@dataclass(frozen=True)
class SheetPlan:
    interval_ms: int
    positions_ms: tuple[int, ...]

    @property
    def sheet_count(self) -> int:
        return math.ceil(len(self.positions_ms) / FRAMES_PER_SHEET)

    def sheet(self, index: int) -> tuple[int, ...]:
        return self.positions_ms[index * FRAMES_PER_SHEET : (index + 1) * FRAMES_PER_SHEET]


def plan_sheets(duration_ms: int | None) -> SheetPlan:
    """Moments at equal distances over the whole video; none when its length is unknown."""
    if not duration_ms:
        return SheetPlan(SHORTEST_INTERVAL_MS, ())

    interval_ms = SHORTEST_INTERVAL_MS

    if duration_ms > SHORT_VIDEO_MS:
        interval_ms = math.ceil(duration_ms / MAX_FRAMES / 1000) * 1000

    return SheetPlan(interval_ms, tuple(range(0, duration_ms, interval_ms)))


def sheet_key(index: int) -> str:
    return f"{PICTURES_VERSION}-{index:04d}"


def compose_sheet(frames: Sequence[Path | None], output: Path) -> tuple[int, int] | None:
    """One picture with the frames row by row. A missing frame leaves its place dark.

    Returns the size of one frame, or None when there is no frame at all.
    """
    first = next((frame for frame in frames if frame is not None), None)

    if first is None:
        return None

    with Image.open(first) as image:
        width, height = image.size

    rows = math.ceil(len(frames) / SHEET_COLUMNS)
    sheet = Image.new("RGB", (width * min(len(frames), SHEET_COLUMNS), height * rows))

    for index, frame in enumerate(frames):
        if frame is None:
            continue

        with Image.open(frame) as image:
            place = (index % SHEET_COLUMNS * width, index // SHEET_COLUMNS * height)
            # A stream can change its picture size halfway.
            sheet.paste(image if image.size == (width, height) else image.resize((width, height)), place)

    sheet.save(output, "JPEG", quality=JPEG_QUALITY)

    return width, height


def most_detailed(frames: Sequence[Path]) -> Path:
    """The frame with the most contrast, so not the black one."""

    def contrast(frame: Path) -> float:
        with Image.open(frame) as image:
            return ImageStat.Stat(image.convert("L")).stddev[0]

    return max(frames, key=contrast)


def save_as_jpeg(frame: Path, output: Path) -> tuple[int, int]:
    with Image.open(frame) as image:
        image.convert("RGB").save(output, "JPEG", quality=JPEG_QUALITY)

        return image.size
