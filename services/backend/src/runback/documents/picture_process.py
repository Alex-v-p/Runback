"""Decodes an image file in a process of its own, with limits on its memory and time.

`read_picture` starts this same module as the process.
"""

import json
import sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from runback.documents.pictures import BrokenImage, ImageFacts, read_upright
from runback.documents.tools import ToolStopped, ToolTimedOut, run_limited

TIMEOUT_SECONDS = 60


def read_picture(path: Path, *, max_side: int, workdir: Path) -> tuple[ImageFacts, Path]:
    """The facts of the image, and a clean upright PNG in `workdir` of at most `max_side`.

    Raises `BrokenImage` for a file that cannot be shown.
    """
    target = workdir / "picture.png"
    # -P keeps the working folder off the import path.
    command = [sys.executable, "-P", "-m", __name__, str(path), str(target), str(max_side)]

    try:
        answer = json.loads(run_limited(command, workdir=workdir, timeout_seconds=TIMEOUT_SECONDS))
    except ToolStopped as error:
        raise BrokenImage("stopped", "Opening this picture takes too much memory or time.") from error
    except ToolTimedOut as error:
        raise BrokenImage("too_slow", "Opening this picture takes too long, so it was stopped.") from error

    if "broken" in answer:
        raise BrokenImage(**answer["broken"])

    taken_local = answer.pop("taken_local")
    facts = ImageFacts(**answer, taken_local=datetime.fromisoformat(taken_local) if taken_local else None)

    return facts, target


def _main(path: str, target: str, max_side: str) -> None:
    try:
        with Path(path).open("rb") as file:
            facts, upright = read_upright(file, max_side=int(max_side))
    except BrokenImage as error:
        json.dump({"broken": {"code": error.code, "detail": error.detail}}, sys.stdout)
        return

    # Read once and then removed, so speed matters more than size.
    upright.save(target, "PNG", compress_level=1)
    json.dump(asdict(facts), sys.stdout, default=datetime.isoformat)


if __name__ == "__main__":
    _main(*sys.argv[1:])
