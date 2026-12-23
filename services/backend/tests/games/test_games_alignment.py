"""Judging whether two versions show the same pictures at the same time."""

import random

from PIL import Image

from runback.games.alignment import FRAME_SIZE, FrameReader, Sample, compare, judge

DURATION_MS = 60_000


def moving_video(seed: int, *, shift_ms: int = 0, noise: int = 0) -> FrameReader:
    """Blocks of 16 pixels that slide one pixel per 50 ms. `shift_ms`: how much later it happens."""
    width, height = FRAME_SIZE
    generator = random.Random(seed)
    blocks = [[generator.randrange(0, 250) for _ in range(320)] for _ in range(height // 12)]
    pattern = [[value for value in blocks[row // 12] for _ in range(16)] for row in range(height)]

    def read(position_ms: int) -> Image.Image:
        start = (position_ms - shift_ms) // 50 + 100
        pixels = [
            min(255, value + noise * ((column + row) % 2))
            for row in range(height)
            for column, value in enumerate(pattern[row][start : start + width])
        ]
        return Image.frombytes("L", FRAME_SIZE, bytes(pixels))

    return read


def test_three_matching_samples_with_one_shift_verify_the_copy():
    result = judge([Sample(position, True, 100) for position in (400_000, 1_500_000, 2_800_000)])

    assert (result.verdict, result.offset_ms) == ("verified", -100)


def test_two_matching_samples_are_not_enough():
    result = judge([Sample(1, True, 0), Sample(2, True, 0), Sample(3, None)])

    assert (result.verdict, result.offset_ms) == ("unverified", None)


def test_a_changing_shift_is_not_verified():
    result = judge([Sample(1, True, 0), Sample(2, True, 400), Sample(3, True, 800)])

    assert result.verdict == "unverified"


def test_the_shift_is_measured_from_the_pictures():
    result = compare(moving_video(1), moving_video(1, shift_ms=350, noise=4), DURATION_MS)

    assert (result.verdict, result.offset_ms) == ("verified", -350)


def test_other_pictures_are_rejected():
    assert compare(moving_video(1), moving_video(2), DURATION_MS).verdict == "rejected"


def test_a_still_picture_says_nothing_about_the_shift():
    still = moving_video(1)(0)

    assert compare(lambda _: still, lambda _: still, DURATION_MS).verdict == "unverified"


def test_unreadable_frames_are_no_disagreement():
    assert compare(moving_video(1), lambda _: None, DURATION_MS).verdict == "unverified"
