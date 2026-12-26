"""Which parts of a video can really be played, judged by what a strict decoder got out of it."""

from bisect import bisect_left
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from itertools import pairwise
from statistics import median
from typing import Literal

from runback.media.contracts import DecodedFrame, DecodedPart
from runback.media.models import RangeState

# Damage is located in steps of this size.
STEP_MS = 1000
# Players read ahead and stumble before the damage itself, so this much in front of it is not promised.
MARGIN_MS = 1000
# Sound and picture seldom end at exactly the declared length.
ENDING_TOLERANCE_MS = 500
# Times of the same picture can be rounded differently.
SAME_TIME_MS = 1

# The list of ranges goes to FFmpeg as one argument, which Linux limits to 128 KiB.
MAX_LEFT_OUT = 1500

START_CHECK = "start_check"
END_CHECK = "end_check"
FULL_CHECK = "full_check"
NOT_CHECKED = "not_checked"


@dataclass(frozen=True)
class Span:
    start_ms: int
    end_ms: int
    state: RangeState
    method: str

    @property
    def length_ms(self) -> int:
        return self.end_ms - self.start_ms


@dataclass(frozen=True)
class Step:
    """A judged piece.

    `silent`: no frames and no complaint, which is a held picture or a missing end. `unclear`: a gap
    that may belong to a complaint about another moment; only decoding this piece alone can tell.
    """

    start_ms: int
    end_ms: int
    outcome: Literal["readable", "failed", "silent", "unclear"]


def judge_part(part: DecodedPart, start_ms: int, end_ms: int) -> list[Step]:
    """Without complaints from the decoder, gaps between frames are how the video was recorded."""
    if part.reported_errors:
        return _judge_steps(part, start_ms, end_ms)

    covered_until = min(round(max(_end_of(part.video), _end_of(part.audio))), end_ms)

    if covered_until <= start_ms:
        return [Step(start_ms, end_ms, "silent")]

    steps = [Step(start_ms, covered_until, "readable")]

    if covered_until < end_ms:
        steps.append(Step(covered_until, end_ms, "silent"))

    return steps


def looks_incomplete(part: DecodedPart, end_ms: int) -> bool:
    """Whether something may be missing: through damage, or because the file could not be read."""
    return (
        part.reported_errors or max(_end_of(part.video), _end_of(part.audio)) < end_ms - ENDING_TOLERANCE_MS
    )


def conclude(steps: Sequence[Step], *, method: str, reaches_end: bool) -> list[Span]:
    """Turns the pieces of one check into ranges. `reaches_end`: the last piece ends the video."""
    outcomes = [step.outcome for step in steps]
    with_frames = [index for index, outcome in enumerate(outcomes) if outcome != "silent"]
    last_with_frames = with_frames[-1] if with_frames else -1
    silent_tail_ms = sum(step.end_ms - step.start_ms for step in steps[last_with_frames + 1 :])
    tail_is_missing = last_with_frames < 0 or (reaches_end and silent_tail_ms > ENDING_TOLERANCE_MS)
    spans: list[Span] = []

    for index, step in enumerate(steps):
        is_missing = step.outcome == "silent" and index > last_with_frames and tail_is_missing
        state: RangeState = "failed" if step.outcome == "failed" or is_missing else "readable"
        spans.append(Span(step.start_ms, step.end_ms, state, method))

    return join(spans)


def with_margin(spans: Sequence[Span]) -> list[Span]:
    """Takes back the promise for the last moments before a failed range."""
    result: list[Span] = []

    for span, following in zip(spans, [*spans[1:], None], strict=True):
        if span.state != "readable" or following is None or following.state != "failed":
            result.append(span)
            continue

        margin_start = max(span.end_ms - MARGIN_MS, span.start_ms)
        result.append(replace(span, end_ms=margin_start))
        result.append(replace(span, start_ms=margin_start, state="unverified"))

    return join(result)


def fill_gaps(spans: Iterable[Span], duration_ms: int | None) -> list[Span]:
    """Adds an unverified range wherever nothing was checked, so that the ranges cover the video."""
    result: list[Span] = []
    position = 0

    for span in sorted(spans, key=lambda span: span.start_ms):
        if span.start_ms > position:
            result.append(Span(position, span.start_ms, "unverified", NOT_CHECKED))

        result.append(span)
        position = max(position, span.end_ms)

    if duration_ms is not None and position < duration_ms:
        result.append(Span(position, duration_ms, "unverified", NOT_CHECKED))

    return join(result)


def join(spans: Iterable[Span]) -> list[Span]:
    joined: list[Span] = []

    for span in spans:
        if span.length_ms <= 0:
            continue

        previous = joined[-1] if joined else None

        if (
            previous is not None
            and (previous.state, previous.method) == (span.state, span.method)
            and previous.end_ms == span.start_ms
        ):
            joined[-1] = replace(previous, end_ms=span.end_ms)
        else:
            joined.append(span)

    return joined


def is_failed_at(spans: Iterable[Span], position_ms: float) -> bool:
    return any(span.state == "failed" and span.start_ms <= position_ms < span.end_ms for span in spans)


def failures_to_leave_out(
    spans: Sequence[Span], duration_ms: int | None
) -> tuple[int | None, tuple[tuple[int, int], ...]]:
    """Where a video has to stop because nothing readable follows (None: nowhere), and the damage before."""
    remaining = list(spans)
    end_ms: int | None = None

    if duration_ms is None or (remaining and remaining[-1].end_ms >= duration_ms):
        while remaining and remaining[-1].state == "failed":
            end_ms = remaining.pop().start_ms

    failures = [(span.start_ms, span.end_ms) for span in remaining if span.state == "failed"]

    return end_ms, tuple(_join_closest(failures, MAX_LEFT_OUT))


def _join_closest(ranges: list[tuple[int, int]], most: int) -> list[tuple[int, int]]:
    """At most this many ranges, by also leaving out the shortest pieces in between."""
    surplus = len(ranges) - most

    if surplus <= 0:
        return ranges

    by_distance = sorted(range(1, len(ranges)), key=lambda index: ranges[index][0] - ranges[index - 1][1])
    joined_to_previous = set(by_distance[:surplus])
    result: list[tuple[int, int]] = []

    for index, (start_ms, end_ms) in enumerate(ranges):
        if index in joined_to_previous:
            start_ms = result.pop()[0]

        result.append((start_ms, end_ms))

    return result


def first_failure_ms(spans: Iterable[Span]) -> int | None:
    return min((span.start_ms for span in spans if span.state == "failed"), default=None)


def _judge_steps(part: DecodedPart, start_ms: int, end_ms: int) -> list[Step]:
    steps: list[Step] = []
    video_from = _first_position(part.video, part.audio, start_ms)
    audio_from = _first_position(part.audio, part.video, start_ms)
    lost_pictures = _lost_pictures(part, end_ms)

    for step_start in range(start_ms, end_ms, STEP_MS):
        step_end = min(step_start + STEP_MS, end_ms)
        has_picture = _covers(part.video, max(step_start, video_from), step_end)
        has_sound = not part.audio or _covers(part.audio, max(step_start, audio_from), step_end)
        outcome: Literal["readable", "failed", "unclear"] = "unclear"

        if has_picture and has_sound:
            outcome = "readable"
        elif not has_picture and any(start < step_end and end > step_start for start, end in lost_pictures):
            outcome = "failed"
        elif has_sound and _is_held_picture(part, step_end):
            outcome = "readable"

        steps.append(Step(step_start, step_end, outcome))

    return steps


def _lost_pictures(part: DecodedPart, end_ms: int) -> list[tuple[float, float]]:
    """From when each picture that could not be decoded should have been on screen, until the next one."""
    lost: list[tuple[float, float]] = []
    starts = [frame.start_ms for frame in part.video]

    for time_ms in part.picture_times:
        following = bisect_left(starts, time_ms - SAME_TIME_MS)
        next_start = starts[following] if following < len(starts) else end_ms

        if next_start > time_ms + SAME_TIME_MS:
            lost.append((time_ms, next_start))

    return lost


def _is_held_picture(part: DecodedPart, step_end: int) -> bool:
    """Whether a gap is a still screen, although the decoder complained somewhere in the part.

    Only for a gap without a lost picture, and next to complete sound when there is any.
    A damaged container can lose a picture without a trace. But it holds sound and pictures side by
    side, so where the sound is complete and pictures follow, nothing was lost.
    """
    is_followed = bool(part.video) and part.video[-1].start_ms >= step_end

    if part.knows_all_pictures:
        return is_followed or bool(part.audio)

    return is_followed and bool(part.audio)


def _first_position(frames: Sequence[DecodedFrame], other: Sequence[DecodedFrame], start_ms: int) -> float:
    """Where these frames have to begin. The first one is rarely exactly at the start of a part, and a
    file may begin with the other kind, such as sound before the first picture.
    """
    if not frames:
        return start_ms

    first = frames[0].start_ms
    is_regular = first - start_ms <= (typical_frame_ms(frames) or 0)

    return first if is_regular or (start_ms == 0 and other) else start_ms


def _covers(frames: Sequence[DecodedFrame], start_ms: float, end_ms: int) -> bool:
    """Whether the frames follow each other from start to end without a hole."""
    if not frames:
        return False

    typical = typical_frame_ms(frames) or STEP_MS
    # Less than one frame, so that a single missing one is noticed.
    allowed_gap = typical * 0.75
    position = start_ms

    for frame in frames:
        if frame.start_ms >= end_ms:
            break

        if frame.start_ms - position > allowed_gap:
            return False

        position = max(position, frame.start_ms + (frame.duration_ms or typical))

    return end_ms - position <= allowed_gap


def _end_of(frames: Sequence[DecodedFrame]) -> float:
    if not frames:
        return 0

    return frames[-1].start_ms + (frames[-1].duration_ms or typical_frame_ms(frames) or 0)


def typical_frame_ms(frames: Sequence[DecodedFrame]) -> float | None:
    durations = [frame.duration_ms for frame in frames if frame.duration_ms]

    if durations:
        return median(durations)

    gaps = [later.start_ms - earlier.start_ms for earlier, later in pairwise(frames)]

    return median(gaps) if gaps else None
