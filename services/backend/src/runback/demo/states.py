"""Puts one year of the demo in trouble, and puts it back.

    docker compose run --rm demo-library python -m runback.demo.states away
    docker compose run --rm demo-library python -m runback.demo.states restore
    docker compose exec api python -m runback.demo.states stop-check

`away`, `refused`, `emptied`, `swapped`, `replaced` and `restore` change files, so they run in the
`demo-library` service, the only one that may write to the demo volume. The app notices at its next
check. `--year Recordings/2023` picks the year; without it, the newest year of the first share that has files.
One year at a time: `restore` first, and one command at a time.

What is moved waits in a hidden folder beside the shares, with a journal that is written before the
first change and lists every file of the year with its checksum. A command that was interrupted is
undone by the next run. `restore` overwrites nothing that the demo did not make itself, and deletes
nothing that it cannot put back.

`stop-check` needs the database and a running worker: it starts a check of the demo sources and
stops it while it runs, through `sources.scan_requests.request_scan`, `jobs.service.get_job` and
`jobs.service.request_cancel`.
"""

import argparse
import hashlib
import json
import logging
import re
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ValidationError

from runback.core.config import get_settings
from runback.core.db import session_scope
from runback.demo.area import DemoArea
from runback.demo.database import connected, demo_source_ids
from runback.demo.large_library import unique_tail
from runback.demo.proof import DemoRefused
from runback.demo.service import DEMO_SHARES
from runback.jobs.service import get_job, request_cancel
from runback.sources.scan_requests import ScanRequest, request_scan

logger = logging.getLogger("runback.demo")

ASIDE = ".runback-demo-aside"
JOURNAL = f"{ASIDE}/journal.json"
OTHER_DISK = "Another disk"
# A file that is being written, before it is renamed into place.
PENDING = "pending"
# Far above any serial number of the large library, so these bytes are new.
NEW_SERIAL = 900_000_000

WAIT_SECONDS = 60.0
POLL_SECONDS = 0.02

State = Literal["away", "refused", "emptied", "swapped", "replaced"]


class Original(BaseModel):
    size: int
    sha256: str


class Journal(BaseModel):
    """What is done to which year. `names` and `files` are relative to the year."""

    state: State
    year: str
    # Every file of the year before the change: restore proves that each is back.
    files: dict[str, Original]
    # Moved out of the year folder.
    names: list[str] = []
    mode: int | None = None
    # The folder that `swapped` adds.
    made: str | None = None
    # False while a change or a restore is under way: the next run finishes undoing it.
    done: bool = False


def change_year(area: DemoArea, state: State, year: str | None = None) -> str:
    """Returns the year that is in trouble now."""
    with area.installation.locked():
        journal = _read_journal(area)

        if journal is not None:
            if journal.done:
                raise DemoRefused("A year is changed already. Run `restore` first.")

            _undo(area, journal)

        _remove_empty_aside(area)
        year = _checked_year(area, year or _newest_year(area))
        journal = _plan(area, state, year)
        _make_folders(area, ASIDE)
        _write_journal(area, journal)
        _apply(area, journal)
        journal.done = True
        _write_journal(area, journal)

    return year


def restore(area: DemoArea) -> str | None:
    """Returns the year that is back, or None when nothing was changed. Safe to repeat.

    It looks at everything first and refuses when an original is missing or altered, or something
    stands where an original has to go. It removes only what a demo command made itself.
    """
    with area.installation.locked():
        journal = _read_journal(area)

        if journal is None:
            _remove_empty_aside(area)
            return None

        journal.done = False
        _write_journal(area, journal)
        _undo(area, journal)

    return journal.year


# ---------------------------------------------------------------- changing


def _plan(area: DemoArea, state: State, year: str) -> Journal:
    # Looks at the whole year first: with a link anywhere in it, nothing is touched at all.
    files = {name: _original(area.path(f"{year}/{name}")) for name in area.files_below(year)}
    journal = Journal(state=state, year=year, files=files)

    if state in ("emptied", "swapped"):
        journal.names = area.children(year)
    elif state == "refused":
        journal.mode = area.path(year).stat().st_mode & 0o7777

    if state == "swapped":
        journal.made = OTHER_DISK
        number = 1

        while journal.made in journal.names:
            number += 1
            journal.made = f"{OTHER_DISK} {number}"

    return journal


def _apply(area: DemoArea, journal: Journal) -> None:
    year = journal.year

    if journal.state == "away":
        _make_folders(area, f"{ASIDE}/{year.rpartition('/')[0]}")
        area.path(year).rename(area.path(f"{ASIDE}/{year}"))
    elif journal.state == "refused":
        area.path(year).chmod(0)
    elif journal.state == "replaced":
        for number, name in enumerate(journal.files):
            _replace_file(area, f"{year}/{name}", number)
    else:
        _make_folders(area, f"{ASIDE}/{year}")

        for name in journal.names:
            area.path(f"{year}/{name}").rename(area.path(f"{ASIDE}/{year}/{name}"))

        if journal.made is not None:
            _make_folders(area, f"{year}/{journal.made}")

            for name, content in _other_disk_files():
                _write_new(area, f"{year}/{journal.made}/{name}", content)


def _replace_file(area: DemoArea, relative: str, number: int) -> None:
    """The file keeps its name and gets other bytes, as after encoding a year again."""
    _make_folders(area, f"{ASIDE}/{relative}".rpartition("/")[0])
    aside = area.path(f"{ASIDE}/{relative}")
    area.path(relative).rename(aside)
    _write_new(area, relative, _replacement(aside, relative, number))


def _replacement(original: Path, name: str, number: int) -> bytes:
    extension = name.rpartition(".")[2].lower()

    return original.read_bytes() + unique_tail(extension, NEW_SERIAL + number)


def _other_disk_files() -> list[tuple[str, bytes]]:
    return [
        (f"Note {number}.txt", f"Made-up file {number} of another disk.\n".encode()) for number in (1, 2, 3)
    ]


def _write_new(area: DemoArea, relative: str, content: bytes) -> None:
    """Appears whole or not at all, and never over something that is there."""
    pending = area.path(f"{ASIDE}/{PENDING}")
    pending.unlink(missing_ok=True)

    with pending.open("xb") as output:
        output.write(content)

    target = area.path(relative)

    if target.exists():
        raise DemoRefused(f"{relative} is in the way.")

    pending.rename(target)


# ---------------------------------------------------------------- putting back


def _undo(area: DemoArea, journal: Journal) -> None:
    # The journal is a file in the demo folder, but is checked like anything else that names a path.
    year = _checked_year_name(area, journal.year)
    aside = f"{ASIDE}/{year}"

    if journal.state == "refused":
        # First: nothing can be looked at before.
        area.path(year).chmod(journal.mode or 0o755)

    _check_before_putting_back(area, journal)

    if journal.state == "away":
        if area.path(aside).is_dir():
            _make_folders(area, year.rpartition("/")[0])
            area.path(aside).rename(area.path(year))
    elif journal.state == "replaced":
        for name in journal.files:
            if area.path(f"{aside}/{name}").is_file():
                area.path(f"{aside}/{name}").replace(area.path(f"{year}/{name}"))
    elif journal.state != "refused":
        _remove_other_disk(area, journal)

        for name in journal.names:
            if area.path(f"{aside}/{name}").exists():
                area.path(f"{aside}/{name}").rename(area.path(f"{year}/{name}"))

    for name, original in journal.files.items():
        _require_original(area, f"{year}/{name}", original)

    _finish(area)


def _check_before_putting_back(area: DemoArea, journal: Journal) -> None:
    """Before the first change: every original is here and unaltered, and nothing is in its way."""
    year = journal.year
    aside = f"{ASIDE}/{year}"

    for number, (name, original) in enumerate(journal.files.items()):
        is_aside = area.path(f"{aside}/{name}").exists()
        _require_original(area, f"{aside}/{name}" if is_aside else f"{year}/{name}", original)
        target = area.path(f"{year}/{name}")

        if journal.state == "replaced" and is_aside and target.exists():
            replacement = _replacement(area.path(f"{aside}/{name}"), name, number)

            if not target.is_file() or target.read_bytes() != replacement:
                raise DemoRefused(f"{year}/{name} changed since, so it is not overwritten.")

    if journal.state == "away" and area.path(aside).is_dir() and area.path(year).exists():
        raise DemoRefused(f"{year} is there again, so it is not overwritten.")

    for name in journal.names:
        if area.path(f"{aside}/{name}").exists() and area.path(f"{year}/{name}").exists():
            raise DemoRefused(f"{year}/{name} is in the way of the one that was moved.")

    if journal.made is not None and area.path(f"{year}/{journal.made}").exists():
        ours = dict(_other_disk_files())

        for name in area.children(f"{year}/{journal.made}"):
            path = area.path(f"{year}/{journal.made}/{name}")

            if name not in ours or not path.is_file() or path.read_bytes() != ours[name]:
                raise DemoRefused(f"{year}/{journal.made}/{name} is not from the demo, so it stays.")


def _remove_other_disk(area: DemoArea, journal: Journal) -> None:
    """Only the files that `swapped` wrote, which were just compared."""
    folder = f"{journal.year}/{journal.made}"

    if journal.made is None or not area.path(folder).is_dir():
        return

    for name in area.children(folder):
        area.path(f"{folder}/{name}").unlink()

    area.path(folder).rmdir()


def _finish(area: DemoArea) -> None:
    """Removes the journal and the folders that are empty now. Never a file that was not put back."""
    area.path(f"{ASIDE}/{PENDING}").unlink(missing_ok=True)
    left = [name for name in area.files_below(ASIDE) if name not in ("journal.json", "journal.json.new")]

    if left:
        raise DemoRefused(f"Files are still in {ASIDE} and stay there: {', '.join(left[:5])}")

    area.path(f"{JOURNAL}.new").unlink(missing_ok=True)
    area.path(JOURNAL).unlink()
    _remove_empty_aside(area)


def _remove_empty_aside(area: DemoArea) -> None:
    """Without a journal the hidden folder holds no originals; `rmdir` would fail if it did."""
    if not area.path(ASIDE).is_dir():
        return

    area.path(f"{ASIDE}/{PENDING}").unlink(missing_ok=True)
    area.path(f"{JOURNAL}.new").unlink(missing_ok=True)

    if area.files_below(ASIDE):
        raise DemoRefused(f"There are files in {ASIDE} without a journal. Look at them first.")

    _remove_empty_folders(area, ASIDE)


def _remove_empty_folders(area: DemoArea, relative: str) -> None:
    for name in area.children(relative):
        _remove_empty_folders(area, f"{relative}/{name}")

    area.path(relative).rmdir()


def _original(path: Path) -> Original:
    with path.open("rb") as content:
        digest = hashlib.file_digest(content, "sha256")

    return Original(size=path.stat().st_size, sha256=digest.hexdigest())


def _require_original(area: DemoArea, relative: str, original: Original) -> None:
    path = area.path(relative)

    if not path.is_file() or _original(path) != original:
        raise DemoRefused(f"{relative} is missing or altered. Nothing is removed; look at it first.")


# ---------------------------------------------------------------- choosing and remembering


def _newest_year(area: DemoArea) -> str:
    root = DEMO_SHARES[area.settings.demo_library].roots[0]
    years = [name for name in area.children(root) if re.fullmatch(r"(19|20)[0-9]{2}", name)]
    # An empty year would show nothing when it goes away.
    years = [name for name in years if area.files_below(f"{root}/{name}")]

    if not years:
        raise DemoRefused("This demo library has no year folders. Use the mixed-smb or large one.")

    return f"{root}/{years[-1]}"


def _checked_year(area: DemoArea, year: str) -> str:
    _checked_year_name(area, year)

    if not area.path(year).is_dir():
        raise DemoRefused(f"There is no folder {year} in the demo library.")

    return year


def _checked_year_name(area: DemoArea, year: str) -> str:
    """A year folder of a demo share, such as Recordings/2023. Nothing else is ever changed."""
    root, _, name = year.partition("/")
    roots = DEMO_SHARES[area.settings.demo_library].roots

    if root not in roots or not re.fullmatch(r"(19|20)[0-9]{2}", name):
        raise DemoRefused("Choose a year of a demo share, such as Recordings/2023.")

    return year


def _read_journal(area: DemoArea) -> Journal | None:
    path = area.path(JOURNAL)

    if not path.exists():
        return None

    try:
        return Journal.model_validate_json(path.read_bytes())
    except ValidationError as error:
        raise DemoRefused(
            f"{JOURNAL} in the demo folder is damaged, so nothing is changed. The originals are still in "
            f"{ASIDE}. Remove the demo stack with its volumes to start again."
        ) from error


def _write_journal(area: DemoArea, journal: Journal) -> None:
    temporary = area.path(f"{JOURNAL}.new")
    temporary.unlink(missing_ok=True)

    with temporary.open("x", encoding="utf-8") as output:
        output.write(json.dumps(journal.model_dump(), indent=2) + "\n")

    temporary.replace(area.path(JOURNAL))


def _make_folders(area: DemoArea, relative: str) -> None:
    path = ""

    for part in relative.split("/"):
        path = f"{path}/{part}" if path else part
        area.path(path).mkdir(exist_ok=True)


def stop_check() -> bool:
    """Starts a check and stops it while it runs. False when it was over before that."""
    with session_scope() as db:
        source_ids = demo_source_ids(db)
        job_id = request_scan(db, ScanRequest(source_ids=source_ids), by_owner=True, slot="demo").id

    give_up_at = time.monotonic() + WAIT_SECONDS

    while time.monotonic() < give_up_at:
        with session_scope() as db:
            job = get_job(db, job_id)

            # Progress means that it is looking at files. The check notices a stop within a second, and
            # in any case before it saves what it saw.
            if job.state == "running" and job.progress_done is not None:
                request_cancel(db, job_id)
                break

            if job.state not in ("queued", "running"):
                return False

        time.sleep(POLL_SECONDS)
    else:
        with session_scope() as db:
            request_cancel(db, job_id)

        raise DemoRefused("The check did not start. Is the worker running?")

    while time.monotonic() < give_up_at:
        with session_scope() as db:
            state = get_job(db, job_id).state

        if state != "running":
            return state == "cancelled"

        time.sleep(POLL_SECONDS)

    raise DemoRefused("The worker did not stop the check in time.")


def main(arguments: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(prog="python -m runback.demo.states")
    parser.add_argument(
        "action",
        choices=("away", "refused", "emptied", "swapped", "replaced", "restore", "stop-check"),
    )
    parser.add_argument("--year", help="such as Recordings/2023")
    given = parser.parse_args(arguments)

    try:
        area = DemoArea.open(get_settings())

        if given.action == "stop-check":
            with connected():
                stopped = stop_check()

            logger.info(
                "Stopped a check halfway" if stopped else "The check was done before it could be stopped"
            )
            return 0 if stopped else 1

        if given.action == "restore":
            year = restore(area)
            logger.info(f"{year} is back" if year else "Nothing to put back")
        else:
            year = change_year(area, given.action, given.year)
            logger.info("%s is %s now. Check the sources in the app to see it.", year, given.action)
    except (DemoRefused, OSError) as error:
        logger.error("%s", error)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
