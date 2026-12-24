"""Puts one year of the demo in trouble, and puts it back.

    docker compose run --rm demo-library python -m runback.demo.states away
    docker compose run --rm demo-library python -m runback.demo.states restore
    docker compose exec api python -m runback.demo.states stop-check

`away`, `refused`, `emptied`, `swapped`, `replaced` and `restore` change files, so they run in the
`demo-library` service, the only one that may write to the demo volume. The app notices at its next
check. `--year Recordings/2023` picks the year; without it, the newest year of the first share that has files.
One year at a time: `restore` first.

What is moved waits in a hidden folder beside the shares, with a journal that is written before the
first change, so `restore` also repairs a command that was interrupted.

`stop-check` needs the database and a running worker: it starts a check of the demo sources and
stops it while it runs, through `sources.scan_requests.request_scan`, `jobs.service.get_job` and
`jobs.service.request_cancel`.
"""

import argparse
import json
import logging
import re
import shutil
import sys
import time
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel

from runback.core.config import get_settings
from runback.core.db import session_scope
from runback.demo.area import DemoArea, DemoRefused
from runback.demo.database import connected, demo_source_ids
from runback.demo.large_library import unique_tail
from runback.demo.service import DEMO_SHARES
from runback.jobs.service import get_job, request_cancel
from runback.sources.scan_requests import ScanRequest, request_scan

logger = logging.getLogger("runback.demo")

ASIDE = ".runback-demo-aside"
JOURNAL = f"{ASIDE}/journal.json"
OTHER_DISK = "Another disk"
# Far above any serial number of the large library, so these bytes are new.
NEW_SERIAL = 900_000_000

WAIT_SECONDS = 60.0
POLL_SECONDS = 0.02

State = Literal["away", "refused", "emptied", "swapped", "replaced"]


class Journal(BaseModel):
    """What was done to which year. `names` and `files` are relative to the year."""

    state: State
    year: str
    # Moved out of the year folder.
    names: list[str] = []
    # Given other bytes; the originals are aside under the same path.
    files: list[str] = []
    mode: int | None = None


def change_year(area: DemoArea, state: State, year: str | None = None) -> str:
    """Returns the year that is in trouble now."""
    if area.path(JOURNAL).exists():
        raise DemoRefused("A year is changed already. Run `restore` first.")

    year = _checked_year(area, year or _newest_year(area))
    journal = Journal(state=state, year=year)

    # Looks at the whole year first: with a link anywhere in it, nothing is touched at all.
    files = area.files_below(year)

    if state in ("emptied", "swapped"):
        journal.names = area.children(year)
    elif state == "replaced":
        journal.files = files
    elif state == "refused":
        journal.mode = area.path(year).stat().st_mode & 0o7777

    _make_folders(area, ASIDE)
    _write_journal(area, journal)

    if state == "away":
        _make_folders(area, f"{ASIDE}/{year.rpartition('/')[0]}")
        area.path(year).rename(area.path(f"{ASIDE}/{year}"))
    elif state == "refused":
        area.path(year).chmod(0)
    elif state == "replaced":
        _replace_files(area, journal)
    else:
        _move_aside(area, journal)

        if state == "swapped":
            _put_other_disk(area, journal)

    return year


def restore(area: DemoArea) -> str | None:
    """Returns the year that is back, or None when nothing was changed. Safe to repeat."""
    journal_file = area.path(JOURNAL)

    if not journal_file.is_file():
        return None

    journal = Journal.model_validate_json(journal_file.read_bytes())
    # The journal is a file in the demo folder, but is checked like anything else that names a path.
    year = _checked_year_name(area, journal.year)
    aside = f"{ASIDE}/{year}"

    if journal.state == "away":
        if area.path(aside).is_dir():
            area.path(year).parent.mkdir(exist_ok=True)
            area.path(aside).rename(area.path(year))
    elif journal.state == "refused":
        area.path(year).chmod(journal.mode or 0o755)
    elif journal.state == "replaced":
        for name in journal.files:
            if area.path(f"{aside}/{name}").is_file():
                area.path(f"{aside}/{name}").replace(area.path(f"{year}/{name}"))
    else:
        # A year that had a folder of this name itself keeps it.
        is_ours = journal.state == "swapped" and OTHER_DISK not in journal.names

        if is_ours and area.path(f"{year}/{OTHER_DISK}").is_dir():
            # Refuses on a link below, before anything is removed.
            area.files_below(f"{year}/{OTHER_DISK}")
            shutil.rmtree(area.path(f"{year}/{OTHER_DISK}"))

        for name in journal.names:
            if area.path(f"{aside}/{name}").exists():
                area.path(f"{aside}/{name}").rename(area.path(f"{year}/{name}"))

    area.files_below(ASIDE)
    shutil.rmtree(area.path(ASIDE))

    return year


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


def _move_aside(area: DemoArea, journal: Journal) -> None:
    _make_folders(area, f"{ASIDE}/{journal.year}")

    for name in journal.names:
        area.path(f"{journal.year}/{name}").rename(area.path(f"{ASIDE}/{journal.year}/{name}"))


def _put_other_disk(area: DemoArea, journal: Journal) -> None:
    """A few files that the library never saw, as when another disk is in the same drive."""
    area.path(f"{journal.year}/{OTHER_DISK}").mkdir()

    for number in range(1, 4):
        path = area.path(f"{journal.year}/{OTHER_DISK}/Note {number}.txt")

        with path.open("x", encoding="utf-8") as output:
            output.write(f"Made-up file {number} of another disk.\n")


def _replace_files(area: DemoArea, journal: Journal) -> None:
    """Every file keeps its name and gets other bytes, as after encoding a year again."""
    for number, name in enumerate(journal.files):
        original = area.path(f"{journal.year}/{name}")
        folder = f"{ASIDE}/{journal.year}/{name}".rpartition("/")[0]
        _make_folders(area, folder)
        aside = area.path(f"{ASIDE}/{journal.year}/{name}")
        original.rename(aside)

        extension = name.rpartition(".")[2].lower()

        with area.path(f"{journal.year}/{name}").open("xb") as output:
            output.write(aside.read_bytes() + unique_tail(extension, NEW_SERIAL + number))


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
