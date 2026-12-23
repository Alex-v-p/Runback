"""Whether two versions of a recording show the same pictures at the same time, and with what shift.

A few separated frames of the original are looked up around the same position in the copy. Agreement at
several of them verifies the copy, clear disagreement rejects the alignment, and anything less says that
there is too little evidence. A still or empty picture proves nothing about the shift.
"""

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from statistics import correlation, median_low
from typing import Literal

from PIL import Image, ImageStat

# A small grey picture: enough to recognise a scene, too coarse to see compression.
FRAME_SIZE = (64, 36)
SAMPLE_POSITIONS = (0.1, 0.25, 0.4, 0.55, 0.7, 0.85)

COARSE_STEP_MS = 200
COARSE_REACH_MS = 1000
FINE_STEPS_MS = (-100, -50, 50, 100)

# Unlikeness of two frames, from 0 (the same but for brightness and contrast) to about 100 (unrelated).
# Measured on the synthetic demo videos: copies stay below 3, also at very low quality, and recordings
# of the same game with nearly the same background start at 8.
SAME_PICTURE = 5.0
OTHER_PICTURE = 8.0
# How much worse the other moments nearby must fit before the shift counts as measured.
CLEAR_MARGIN = 2.0
FLAT_PICTURE = 3.0

MIN_AGREEING_SAMPLES = 3
MIN_DISAGREEING_SAMPLES = 2
MAX_SHIFT_SPREAD_MS = 150

Verdict = Literal["verified", "rejected", "unverified"]
# The frame at a position in one of the two files, or None when it cannot be read.
FrameReader = Callable[[int], Image.Image | None]


@dataclass(frozen=True)
class Sample:
    """One place in the original. `shift_ms`: how much later it is in the copy; None when unclear."""

    position_ms: int
    agrees: bool | None
    shift_ms: int | None = None


@dataclass(frozen=True)
class AlignmentResult:
    verdict: Verdict
    reason: str
    # Add this to a position in the copy to get the position in the original.
    offset_ms: int | None = None


def judge(samples: Sequence[Sample]) -> AlignmentResult:
    agreeing = [sample for sample in samples if sample.agrees]
    disagreeing = [sample for sample in samples if sample.agrees is False]
    shifts = sorted(sample.shift_ms for sample in agreeing if sample.shift_ms is not None)

    if len(disagreeing) >= MIN_DISAGREEING_SAMPLES and len(disagreeing) > len(agreeing):
        return AlignmentResult(
            "rejected", f"The pictures differ at {len(disagreeing)} of {len(samples)} places."
        )

    if disagreeing:
        return AlignmentResult("unverified", "The pictures match at some places and differ at others.")

    if len(shifts) < MIN_AGREEING_SAMPLES:
        return AlignmentResult("unverified", "There were too few clear pictures to compare.")

    if shifts[-1] - shifts[0] > MAX_SHIFT_SPREAD_MS:
        return AlignmentResult("unverified", "The pictures match, but not with one constant shift.")

    shift = median_low(shifts)

    return AlignmentResult(
        "verified", f"The pictures match at {len(shifts)} separate places.", offset_ms=-shift or 0
    )


def compare(
    original: FrameReader, copy: FrameReader, duration_ms: int, check_stop: Callable[[], None] = lambda: None
) -> AlignmentResult:
    samples: list[Sample] = []

    for part in SAMPLE_POSITIONS:
        check_stop()
        samples.append(_sample(original, copy, round(duration_ms * part), duration_ms))

    return judge(samples)


def _sample(original: FrameReader, copy: FrameReader, position_ms: int, duration_ms: int) -> Sample:
    wanted = original(position_ms)

    if wanted is None:
        return Sample(position_ms, None)

    differences: dict[int, float] = {}

    def try_shift(shift: int) -> None:
        if shift in differences or not 0 <= position_ms + shift < duration_ms:
            return

        frame = copy(position_ms + shift)

        if frame is not None:
            differences[shift] = _difference(wanted, frame)

    # Smallest shift first, so that equal fits prefer no shift.
    for step in range(0, COARSE_REACH_MS + 1, COARSE_STEP_MS):
        try_shift(step)
        try_shift(-step)

    if not differences:
        return Sample(position_ms, None)

    around = min(differences, key=lambda shift: (differences[shift], abs(shift)))

    for step in FINE_STEPS_MS:
        try_shift(around + step)

    best = min(differences, key=lambda shift: (differences[shift], abs(shift)))

    if differences[best] > OTHER_PICTURE:
        return Sample(position_ms, False)

    if differences[best] > SAME_PICTURE or _is_flat(wanted):
        return Sample(position_ms, None)

    # The far ends of the search must fit worse, or the scene is still and any shift would do.
    far = [
        difference for shift, difference in differences.items() if abs(shift - best) >= COARSE_REACH_MS / 2
    ]
    is_clear = bool(far) and min(far) - differences[best] >= CLEAR_MARGIN

    return Sample(position_ms, True, best if is_clear else None)


def _difference(first: Image.Image, second: Image.Image) -> float:
    left, right = first.tobytes(), second.tobytes()

    if _is_flat(first) or _is_flat(second):
        # An empty picture has no pattern to compare; only another empty one is like it.
        return 0.0 if _is_flat(first) and _is_flat(second) else 100.0

    # Correlation, because a copy may be a little brighter or have less contrast.
    return math.sqrt(max(0.0, 1 - correlation(left, right))) * 100


def _is_flat(frame: Image.Image) -> bool:
    return ImageStat.Stat(frame).stddev[0] < FLAT_PICTURE
