"""Small grey frames of a video, to compare two versions with.

ASSUMPTION(B5): a stopgap until `media.service.extract_frame` is merged; it should replace `_read_frame`,
because it also knows the damaged ranges. Until then this has the same limits as `media.ffmpeg`: local
files only, no playlists or other formats that open more files, and limits on time and memory. The output
is one small picture.
"""

import os
import subprocess
from pathlib import Path

from PIL import Image

from runback.games.alignment import FRAME_SIZE, FrameReader

FRAME_TIMEOUT_SECONDS = 60
# Address space, so more than what is really used.
MEMORY_LIMIT_BYTES = 4 * 1024**3
ALLOWED_FORMATS = "mov,matroska,avi,mpegts,mpeg,flv,asf"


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
        *("prlimit", f"--as={MEMORY_LIMIT_BYTES}", "--core=0", "--"),
        *("ffmpeg", "-v", "error", "-nostdin"),
        *("-protocol_whitelist", "file", "-format_whitelist", ALLOWED_FORMATS),
        *("-ss", f"{position_ms / 1000:.3f}", "-i", f"file:{path}"),
        *("-map", "0:v:0", "-frames:v", "1", "-vf", f"scale={width}:{height}:flags=area,format=gray"),
        *("-f", "rawvideo", "pipe:1"),
    ]

    # One memory pool per thread would count towards the address space limit.
    environment = {"PATH": os.environ.get("PATH", os.defpath), "MALLOC_ARENA_MAX": "2"}

    try:
        run = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=FRAME_TIMEOUT_SECONDS,
            env=environment,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None

    # No frame at this position, or a damaged one.
    if run.returncode != 0 or len(run.stdout) != width * height:
        return None

    return Image.frombytes("L", FRAME_SIZE, run.stdout)
