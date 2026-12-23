"""Small grey frames of a video, to compare two versions with."""

from datetime import timedelta
from pathlib import Path

from PIL import Image

from runback.games.alignment import FRAME_SIZE, FrameReader
from runback.jobs.contracts import RetryableJobError
from runback.media.contracts import MediaToolError, StopCheck
from runback.media.service import OpenVideo, extract_frame

# Larger than what is compared: the last step down averages, so that compression does not count.
EXTRACTED_WIDTH = FRAME_SIZE[0] * 5

RETRY_AFTER = timedelta(minutes=5)


def frame_reader(video: OpenVideo, scratch_dir: Path, check_stop: StopCheck | None = None) -> FrameReader:
    """Repeated positions are read once. A share or disk that fails is no evidence: the job tries again."""
    frames: dict[int, Image.Image | None] = {}

    def read(position_ms: int) -> Image.Image | None:
        if position_ms not in frames:
            frames[position_ms] = _read_frame(video, position_ms, scratch_dir, check_stop)

        return frames[position_ms]

    return read


def _read_frame(
    video: OpenVideo, position_ms: int, scratch_dir: Path, check_stop: StopCheck | None
) -> Image.Image | None:
    output = scratch_dir / "compared-frame.png"

    try:
        extract_frame(
            video,
            position_ms,
            output,
            scratch_dir=scratch_dir,
            max_width=EXTRACTED_WIDTH,
            check_stop=check_stop,
        )
    except MediaToolError as problem:
        if problem.code in ("source_unreadable", "no_space"):
            raise RetryableJobError(problem.code, problem.detail, RETRY_AFTER) from problem

        # No frame at this position, or a damaged one.
        return None

    with Image.open(output) as picture:
        return picture.convert("L").resize(FRAME_SIZE, Image.Resampling.BOX)
