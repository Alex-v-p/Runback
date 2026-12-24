"""Asks whether a source answers at all, by reading its own folder with a time limit.

In a process of its own, because a read on a hanging share cannot be ended in a thread:
`python -m runback.jobs.answering <mount> <folder of the source>` ends with 0 when it answers.
"""

import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from runback.sources.local import LocalFileSource

# Long enough for the disks of a NAS that slept.
LONGEST_ANSWER_SECONDS = 30.0


def sources_answer(mount: Path, root_paths: Sequence[str], limit: float | None = None) -> bool:
    """Whether all of them do. True without any: then nobody is waited for."""
    give_up_at = time.monotonic() + (LONGEST_ANSWER_SECONDS if limit is None else limit)
    readers = [
        subprocess.Popen(
            [sys.executable, "-m", "runback.jobs.answering", str(mount), root_path],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for root_path in root_paths
    ]

    try:
        return all(reader.wait(max(0.0, give_up_at - time.monotonic())) == 0 for reader in readers)
    except subprocess.TimeoutExpired:
        return False
    finally:
        for reader in readers:
            # Not waited for: one that hangs may only end when its share is back.
            reader.kill()


def main(mount: str, root_path: str) -> int:
    # An empty folder answered too. Whether it is the right one is up to the scan.
    return 0 if LocalFileSource(Path(mount), root_path).check("").state in ("healthy", "unverified") else 1


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
