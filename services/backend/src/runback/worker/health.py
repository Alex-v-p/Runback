"""The worker's sign of life, and the check a container runs: `python -m runback.worker.health`.

The worker touches the file after each round of upkeep that reached the database. A worker that hangs,
lost one of its threads or cannot reach the database therefore turns unhealthy.
"""

import sys
import tempfile
import time
from datetime import timedelta
from pathlib import Path

# Private to the container, so each worker is judged by its own file.
HEARTBEAT_FILE = Path(tempfile.gettempdir()) / "runback-worker-heartbeat"
LONGEST_SILENCE = timedelta(seconds=60)


def beat(file: Path = HEARTBEAT_FILE) -> None:
    file.touch()


def is_alive(file: Path = HEARTBEAT_FILE, longest_silence: timedelta = LONGEST_SILENCE) -> bool:
    try:
        last_beat = file.stat().st_mtime
    except FileNotFoundError:
        return False

    return time.time() - last_beat <= longest_silence.total_seconds()


if __name__ == "__main__":
    sys.exit(0 if is_alive() else 1)
