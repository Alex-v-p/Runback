"""Running the readers of unknown files (Poppler, Tesseract, our picture reader) with limits.

They parse files nobody vetted, so each run is a process of its own that the limits on time, memory
and output can end.
"""

import subprocess
from collections.abc import Callable
from pathlib import Path

# Two of these run at once by default (RUNBACK_WORKER_CPU), in a worker that may use 2 GB in all.
MEMORY_LIMIT_BYTES = 800 * 1024 * 1024
OUTPUT_LIMIT_BYTES = 64 * 1024 * 1024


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
    accept_warning: Callable[[str], bool] | None = None,
) -> str:
    """Runs a command and returns what it printed. Files it writes belong in `workdir`.

    Poppler reports success after skipping what it could not read, and only prints a warning. With
    `accept_warning`, every line it prints is shown to that function, and one it refuses counts as a
    failure.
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

    message = error_file.read_bytes()[:4000].decode("utf-8", "replace")

    # Poppler ends in the normal way when it cannot get memory, but says so.
    if result.returncode < 0 or (result.returncode != 0 and "Out of memory" in message):
        raise ToolStopped

    if result.returncode != 0:
        raise ToolFailed(message)

    if accept_warning is not None and not all(map(accept_warning, message.splitlines())):
        raise ToolFailed(message)

    return output_file.read_bytes().decode("utf-8", "replace")
