from runback.media import ranges
from runback.media.contracts import DecodedFrame, DecodedPart
from runback.media.ranges import (
    Span,
    Step,
    conclude,
    failures_to_leave_out,
    fill_gaps,
    judge_part,
    with_margin,
)

FRAME_MS = 100


def frames(*intervals: tuple[int, int], duration: int | None = FRAME_MS) -> tuple[DecodedFrame, ...]:
    return tuple(
        DecodedFrame(start, duration) for first, last in intervals for start in range(first, last, FRAME_MS)
    )


def states(spans: list[Span]) -> list[tuple[int, int, str]]:
    return [(span.start_ms, span.end_ms, span.state) for span in spans]


def test_a_hole_is_damage_only_when_the_decoder_complained():
    video = frames((0, 2000), (4000, 6000))

    quiet = judge_part(DecodedPart(video, (), reported_errors=False), 0, 6000)
    complaining = judge_part(DecodedPart(video, (), reported_errors=True), 0, 6000)

    assert [step.outcome for step in quiet] == ["readable"]
    assert [step.outcome for step in complaining] == [
        *("readable", "readable"),
        *("unclear", "unclear"),
        *("readable", "readable"),
    ]


def test_one_missing_picture_marks_only_its_own_second():
    recorded = frames((0, 3000))
    video = tuple(frame for frame in recorded if frame.start_ms != 1500)
    times = tuple(frame.start_ms for frame in recorded)

    steps = judge_part(DecodedPart(video, (), reported_errors=True, picture_times=times), 0, 3000)

    assert [step.outcome for step in steps] == ["readable", "failed", "readable"]


def test_a_picture_that_was_held_is_not_damage_when_nothing_was_lost():
    recorded = frames((0, 1000), (3000, 5000))
    video = tuple(frame for frame in recorded if frame.start_ms != 4500)
    times = tuple(frame.start_ms for frame in recorded)
    part = DecodedPart(video, (), reported_errors=True, picture_times=times, knows_all_pictures=True)

    assert [step.outcome for step in judge_part(part, 0, 5000)] == [*["readable"] * 4, "failed"]


def test_complete_sound_next_to_a_held_picture_means_that_nothing_was_lost():
    part = DecodedPart(frames((0, 1000), (3000, 4000)), frames((0, 4000)), reported_errors=True)

    assert [step.outcome for step in judge_part(part, 0, 4000)] == ["readable"] * 4


def test_only_a_failed_ending_stops_a_version():
    middle = Span(5000, 6000, "failed", "full_check")
    good = [Span(0, 5000, "readable", "full_check"), middle, Span(6000, 9000, "readable", "full_check")]
    ending = [*good, Span(9000, 12_000, "failed", "full_check")]

    assert failures_to_leave_out(good, 9000) == (None, ((5000, 6000),))
    assert failures_to_leave_out(ending, 12_000) == (9000, ((5000, 6000),))
    assert failures_to_leave_out([Span(0, 9000, "failed", "full_check")], 9000) == (0, ())


def test_missing_sound_is_suspect_too():
    part = DecodedPart(frames((0, 3000)), frames((0, 1000), (2000, 3000)), reported_errors=True)

    assert [step.outcome for step in judge_part(part, 0, 3000)] == ["readable", "unclear", "readable"]


def test_a_picture_that_starts_after_the_sound_is_not_damage():
    part = DecodedPart(frames((300, 2000)), frames((0, 2000)), reported_errors=True)

    assert [step.outcome for step in judge_part(part, 0, 2000)] == ["readable", "readable"]


def test_frames_without_a_duration_still_follow_each_other():
    part = DecodedPart(frames((0, 2000), duration=None), (), reported_errors=True)

    assert [step.outcome for step in judge_part(part, 0, 2000)] == ["readable", "readable"]


def test_silence_is_a_held_picture_in_the_middle_and_a_missing_end_at_the_end():
    steps = [
        Step(0, 5000, "readable"),
        Step(5000, 9000, "silent"),
        Step(9000, 10_000, "readable"),
        Step(10_000, 12_000, "silent"),
    ]

    assert states(conclude(steps, method="full_check", reaches_end=True)) == [
        (0, 10_000, "readable"),
        (10_000, 12_000, "failed"),
    ]


def test_a_slightly_short_ending_is_normal():
    steps = [Step(0, 9700, "readable"), Step(9700, 10_000, "silent")]

    assert states(conclude(steps, method="full_check", reaches_end=True)) == [(0, 10_000, "readable")]


def test_a_part_without_any_frame_has_failed():
    steps = [Step(9000, 12_000, "silent")]

    assert states(conclude(steps, method="end_check", reaches_end=True)) == [(9000, 12_000, "failed")]


def test_the_moments_before_damage_are_not_promised():
    spans = [Span(0, 8000, "readable", "full_check"), Span(8000, 12_000, "failed", "full_check")]

    assert states(with_margin(spans)) == [
        (0, 7000, "readable"),
        (7000, 8000, "unverified"),
        (8000, 12_000, "failed"),
    ]


def test_everything_that_was_not_checked_is_unverified():
    checks = [Span(0, 3000, "readable", "start_check"), Span(29_000, 32_000, "readable", "end_check")]

    assert states(fill_gaps(checks, 32_000)) == [
        (0, 3000, "readable"),
        (3000, 29_000, "unverified"),
        (29_000, 32_000, "readable"),
    ]
    assert states(fill_gaps([], 5000)) == [(0, 5000, "unverified")]


def test_a_list_of_damage_that_is_too_long_loses_the_shortest_pieces_in_between(monkeypatch):
    monkeypatch.setattr(ranges, "MAX_LEFT_OUT", 2)
    spans = [
        Span(0, 1000, "failed", "full_check"),
        Span(1000, 3000, "readable", "full_check"),
        Span(3000, 4000, "failed", "full_check"),
        Span(4000, 5000, "readable", "full_check"),
        Span(5000, 6000, "failed", "full_check"),
        Span(6000, 9000, "readable", "full_check"),
    ]

    assert failures_to_leave_out(spans, 9000) == (None, ((0, 1000), (3000, 6000)))
