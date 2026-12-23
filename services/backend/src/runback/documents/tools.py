"""Running the readers of unknown files (Poppler, Tesseract, our picture reader) with limits.

They parse files nobody vetted, so each run is a process of its own that the limits on time, memory
and output can end.
"""

import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

# Two of these run at once by default (RUNBACK_WORKER_CPU), in a worker that may use 2 GB in all.
MEMORY_LIMIT_BYTES = 800 * 1024 * 1024
OUTPUT_LIMIT_BYTES = 64 * 1024 * 1024
# Of the error output. A damaged file can give a warning for every object in it.
WARNING_LIMIT_BYTES = 1024 * 1024
MESSAGE_CHARACTERS = 4000


@dataclass(frozen=True)
class Warnings:
    """What a tool that ended well printed as errors, in whole lines."""

    lines: tuple[str, ...]
    # False when there was more than `WARNING_LIMIT_BYTES`. The rest is unknown.
    is_complete: bool


class ToolFailed(Exception):
    """The tool ran and gave up. `message` is its error output, which may quote file content."""

    def __init__(self, message: str) -> None:
        super().__init__("tool failed")

        self.message = message


class ToolStopped(Exception):
    """A limit or a crash ended the tool. That says nothing about whether the file is damaged."""


class ToolTimedOut(Exception):
    pass


class ToolMissing(Exception):
    pass


def run_limited(
    arguments: list[str],
    *,
    workdir: Path,
    timeout_seconds: int,
    accept_warnings: Callable[[Warnings], bool] | None = None,
) -> str:
    """Runs a command and returns what it printed. Files it writes belong in `workdir`.

    Poppler reports success after skipping what it could not read, and only prints a warning. With
    `accept_warnings`, that function gets to see them, and refusing them counts as a failure.
    """
    output_file = workdir / "tool-output.txt"
    error_file = workdir / "tool-errors.txt"
    command = [
        "prlimit",
        f"--as={MEMORY_LIMIT_BYTES}",
        f"--fsize={OUTPUT_LIMIT_BYTES}",
        f"--cpu={timeout_seconds}",
        "--core=0",
        "--",
        *arguments,
    ]
    environment = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LC_ALL": "C.UTF-8", "OMP_THREAD_LIMIT": "1"}

    with output_file.open("wb") as output, error_file.open("wb") as errors:
        try:
            result = subprocess.run(
                command,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=errors,
                cwd=workdir,
                env=environment,
                timeout=timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise ToolTimedOut from error
        except FileNotFoundError as error:
            raise ToolMissing(arguments[0]) from error

    # 127: prlimit could not find the program it was asked to start.
    if result.returncode == 127:
        raise ToolMissing(arguments[0])

    with error_file.open("rb") as errors:
        printed = errors.read(WARNING_LIMIT_BYTES + 1)

    is_complete = len(printed) <= WARNING_LIMIT_BYTES

    if not is_complete:
        # Half a line would look like a warning of another kind.
        printed = printed[: printed.rfind(b"\n") + 1]

    text = printed.decode("utf-8", "replace")
    message = text[:MESSAGE_CHARACTERS]

    # Poppler ends in the normal way when it cannot get memory, but says so.
    if result.returncode < 0 or (result.returncode != 0 and "Out of memory" in text):
        raise ToolStopped

    if result.returncode != 0:
        raise ToolFailed(message)

    if accept_warnings is not None and not accept_warnings(Warnings(tuple(text.splitlines()), is_complete)):
        raise ToolFailed(message)

    return output_file.read_bytes().decode("utf-8", "replace")
