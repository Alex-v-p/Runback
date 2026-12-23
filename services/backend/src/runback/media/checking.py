"""Decoding a part of a recording until it is clear what can be played.

Two things make one decode too little. FFprobe ends without a word when the file system gives an error
halfway, which looks just like a damaged recording. And a complaint does not say which moment it is
about, while pictures that a recorder held for a while look like gaps.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from itertools import groupby

from runback.media.contracts import DecodedPart, MediaToolError, MediaTools, VideoFile
from runback.media.ranges import STEP_MS, Step, judge_part, looks_incomplete

# Reads bytes `start` to `end` of the file and raises `MediaToolError("source_unreadable")` when that fails.
ReadBytes = Callable[[int, int], None]

# A part can hold more than the average, and what is missing may lie behind what was found.
BYTES_MARGIN = 2
MAX_DIRECT_READ_BYTES = 1024**3


@dataclass(frozen=True)
class CheckedPart:
    steps: list[Step]
    is_empty: bool


@dataclass(frozen=True)
class PartChecker:
    tools: MediaTools
    video: VideoFile
    size_bytes: int
    duration_ms: int | None
    read_bytes: ReadBytes

    def check(self, start_ms: int, end_ms: int) -> CheckedPart:
        """No step of the result is `unclear`."""
        part = self._decode(start_ms, end_ms, read_directly=True)

        return CheckedPart(self._settle(part, start_ms, end_ms), _is_empty(part))

    def _settle(self, part: DecodedPart, start_ms: int, end_ms: int) -> list[Step]:
        steps: list[Step] = []

        for outcome, group in groupby(judge_part(part, start_ms, end_ms), key=lambda step: step.outcome):
            same_steps = list(group)

            if outcome == "unclear":
                same_steps = self._look_closer(part, same_steps, start_ms, end_ms)

            steps += same_steps

        return steps

    def _look_closer(
        self, part: DecodedPart, unclear: list[Step], decoded_from: int, decoded_until: int
    ) -> list[Step]:
        """Decodes ever smaller pieces, down to one step, until the complaint is no longer about them."""
        start_ms = unclear[0].start_ms
        end_ms = unclear[-1].end_ms

        if (start_ms, end_ms) != (decoded_from, decoded_until):
            return self._decode_and_settle(start_ms, end_ms)

        if end_ms - start_ms <= STEP_MS or _is_empty(part):
            return [replace(step, outcome="failed") for step in unclear]

        middle_ms = unclear[len(unclear) // 2].start_ms

        return self._decode_and_settle(start_ms, middle_ms) + self._decode_and_settle(middle_ms, end_ms)

    def _decode_and_settle(self, start_ms: int, end_ms: int) -> list[Step]:
        return self._settle(self._decode(start_ms, end_ms, read_directly=False), start_ms, end_ms)

    def _decode(self, start_ms: int, end_ms: int, *, read_directly: bool) -> DecodedPart:
        """Real damage gives the same result twice, as decoding runs on one thread."""
        first = self.tools.decode(self.video, start_ms, end_ms)

        if not looks_incomplete(first, end_ms):
            return first

        if read_directly:
            self.read_bytes(*self._bytes_of(first, start_ms, end_ms))

        second = self.tools.decode(self.video, start_ms, end_ms)

        if second == first or not looks_incomplete(second, end_ms):
            return second

        raise MediaToolError("source_unreadable", "The file could not be read. Its source may be offline.")

    def _bytes_of(self, part: DecodedPart, start_ms: int, end_ms: int) -> tuple[int, int]:
        """Roughly where the part lies in the file, with what should have come after it."""
        bytes_per_ms = self.size_bytes / self.duration_ms if self.duration_ms else None

        if part.byte_range is not None:
            first_byte, last_byte = part.byte_range
        else:
            # Without a length and without anything found, this is the end of the file.
            first_byte = (
                max(self.size_bytes - MAX_DIRECT_READ_BYTES, 0)
                if bytes_per_ms is None
                else round(start_ms * bytes_per_ms)
            )
            last_byte = first_byte

        if bytes_per_ms is None:
            until = self.size_bytes
        else:
            until = last_byte + round(BYTES_MARGIN * (end_ms - start_ms) * bytes_per_ms)

        return first_byte, min(until, self.size_bytes, first_byte + MAX_DIRECT_READ_BYTES)


def _is_empty(part: DecodedPart) -> bool:
    return not part.video and not part.audio
