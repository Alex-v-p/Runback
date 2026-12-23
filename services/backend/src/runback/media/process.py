"""Runs FFmpeg and FFprobe as separate processes with limits on time, memory and output.

The input is somebody's file and can be anything, so a tool must never wait for a keyboard, run
without end or fill a disk.
"""

import os
import re
import signal
import subprocess
import tempfile
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from runback.media.contracts import MediaToolError, StopCheck

# Address space, so more than what is really used. The container's own limit is the last resort.
MEMORY_LIMIT_BYTES = 4 * 1024**3
STOP_CHECK_SECONDS = 2.0
# A damaged file can give a message per frame; the first ones say what is wrong.
KEPT_MESSAGE_BYTES = 8 * 1024

BYTES_READ = re.compile(rb"Statistics: (\d+) bytes read")


@dataclass(frozen=True)
class ToolRun:
    exit_code: int
    output: str
    # What the tool complained about. Holds the path of the file: not for the owner.
    messages: str
    bytes_read: int


def run_tool(
    arguments: Sequence[str],
    *,
    scratch_dir: Path,
    timeout: float,
    max_output_bytes: int,
    check_stop: StopCheck | None = None,
) -> ToolRun:
    """`arguments` is a list and never passes through a shell: a file name is data."""
    command = [
        *("nice", "-n", "10"),
        *("prlimit", f"--as={MEMORY_LIMIT_BYTES}", f"--fsize={max_output_bytes}", "--core=0", "--"),
        *arguments,
    ]

    with tempfile.TemporaryDirectory(dir=scratch_dir, prefix="tool-") as folder:
        workdir = Path(folder)
        output_file = workdir / "output"
        messages_file = workdir / "messages"
        report_file = workdir / "report"
        environment = {
            "PATH": os.environ.get("PATH", os.defpath),
            "LC_ALL": "C.UTF-8",
            # One memory pool per thread would count towards the address space limit.
            "MALLOC_ARENA_MAX": "2",
            # The only place where the tools say how many bytes they read (level 40 is "verbose").
            "FFREPORT": f"file={report_file.name}:level=40",
        }

        with output_file.open("wb") as output, messages_file.open("wb") as messages:
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=messages,
                cwd=workdir,
                env=environment,
                start_new_session=True,
            )

            try:
                exit_code = _wait(process, timeout, check_stop)
            finally:
                _kill(process)

        with messages_file.open("rb") as messages:
            kept_messages = messages.read(KEPT_MESSAGE_BYTES).decode("utf-8", errors="replace")

        return ToolRun(
            exit_code=exit_code,
            output=output_file.read_text(encoding="utf-8", errors="replace"),
            messages=kept_messages,
            bytes_read=_bytes_read(report_file),
        )


def _wait(process: subprocess.Popen[bytes], timeout: float, check_stop: StopCheck | None) -> int:
    deadline = time.monotonic() + timeout

    while True:
        remaining = deadline - time.monotonic()

        if remaining <= 0:
            raise MediaToolError(
                "tool_timeout", "Reading this file took too long, so the app stopped trying."
            )

        try:
            return process.wait(timeout=min(remaining, STOP_CHECK_SECONDS))
        except subprocess.TimeoutExpired:
            if check_stop is not None:
                check_stop()


def _kill(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()


def _bytes_read(report_file: Path) -> int:
    if not report_file.is_file():
        return 0

    with report_file.open("rb") as report:
        return sum(int(found.group(1)) for line in report if (found := BYTES_READ.search(line)))
