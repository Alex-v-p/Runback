"""Small grey frames of a video, to compare two versions with.

ASSUMPTION(B5): a stopgap until `media.service.extract_frame` is merged; it should replace `_read_frame`,
because it also knows the damaged ranges. The limits here follow the same rules: read-only input, local
files only, a time limit.
"""

import subprocess
from pathlib import Path

from PIL import Image

from runback.games.alignment import FRAME_SIZE, FrameReader

FRAME_TIMEOUT_SECONDS = 60


def frame_reader(path: Path) -> FrameReader:
    """Repeated positions are read once."""
    frames: dict[int, Image.Image | None] = {}

    def read(position_ms: int) -> Image.Image | None:
        if position_ms not in frames:
            frames[position_ms] = _read_frame(path, position_ms)

        return frames[position_ms]

    return read


def _read_frame(path: Path, position_ms: int) -> Image.Image | None:
    width, height = FRAME_SIZE
    command = [
        "ffmpeg",
        *("-v", "error", "-nostdin", "-protocol_whitelist", "file"),
        *("-ss", f"{position_ms / 1000:.3f}", "-i", f"file:{path}"),
        *("-map", "0:v:0", "-frames:v", "1", "-vf", f"scale={width}:{height}:flags=area,format=gray"),
        *("-f", "rawvideo", "pipe:1"),
    ]

    try:
        run = subprocess.run(command, capture_output=True, check=False, timeout=FRAME_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        return None

    # No frame at this position, or a damaged one.
    if run.returncode != 0 or len(run.stdout) != width * height:
        return None

    return Image.frombytes("L", FRAME_SIZE, run.stdout)
