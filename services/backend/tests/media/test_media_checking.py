"""Telling damage apart from still screens and from a file system that gives an error."""

from dataclasses import replace
from pathlib import Path

import pytest

from runback.media.checking import PartChecker
from runback.media.contracts import DecodedFrame, DecodedPart, MediaToolError, VideoFile
from runback.media.ffmpeg import FFmpegTools
from runback.media.ranges import conclude, first_failure_ms
from tests.media.conftest import make_recording, overwrite

COMPLETE = DecodedPart(tuple(DecodedFrame(at_ms, 100) for at_ms in range(0, 3000, 100)), (), False)
ENDS_EARLY = replace(COMPLETE, video=COMPLETE.video[:12])
ENDS_EARLIER = replace(COMPLETE, video=COMPLETE.video[:5])
VIDEO = VideoFile(Path("unused"), 0, 0)


class ScriptedTools(FFmpegTools):
    """Gives these results one after the other."""

    def __init__(self, *parts: DecodedPart) -> None:
        super().__init__(Path("unused"))
        self.parts = list(parts)

    def decode(self, video: VideoFile, start_ms: int, end_ms: int) -> DecodedPart:
        return self.parts.pop(0)


def checker(tools: FFmpegTools, video: VideoFile = VIDEO, size_bytes: int = 1000) -> PartChecker:
    return PartChecker(tools, video, size_bytes, 3000, read_bytes=lambda _start, _end: None)


def outcomes(tools: FFmpegTools) -> list[tuple[int, int, str]]:
    steps = checker(tools).check(0, 3000).steps

    return [(step.start_ms, step.end_ms, step.outcome) for step in steps]


def test_a_part_that_comes_back_complete_was_only_a_failed_read():
    assert outcomes(ScriptedTools(ENDS_EARLY, COMPLETE)) == [(0, 3000, "readable")]


def test_the_same_result_twice_is_a_fact():
    assert outcomes(ScriptedTools(ENDS_EARLY, ENDS_EARLY)) == [(0, 1200, "readable"), (1200, 3000, "silent")]


def test_two_different_results_say_nothing_about_the_file():
    with pytest.raises(MediaToolError) as failure:
        outcomes(ScriptedTools(ENDS_EARLY, ENDS_EARLIER))

    assert failure.value.code == "source_unreadable"


def test_a_complete_part_is_decoded_once():
    assert outcomes(ScriptedTools(COMPLETE)) == [(0, 3000, "readable")]


@pytest.mark.parametrize("sound", [True, False])
def test_still_moments_far_from_damage_are_readable(tools: FFmpegTools, tmp_path: Path, sound: bool):
    path = make_recording(tmp_path, "clip.mkv", 20, held="between(mod(t,1),0.2,0.6)", sound=sound)
    overwrite(path, 0.8, 3000)
    video = VideoFile(path, 0, 0, tools.probe(path).frame_rate)
    file_checker = PartChecker(tools, video, path.stat().st_size, 20_000, lambda _start, _end: None)

    steps = file_checker.check(0, 20_000).steps

    spans = conclude(steps, method="full_check", reaches_end=True)
    failure_ms = first_failure_ms(spans)
    assert all(step.outcome != "unclear" for step in steps)
    assert failure_ms is not None
    assert 11_000 <= failure_ms <= 18_000
    assert (spans[-1].end_ms, spans[-1].state) == (20_000, "readable")
