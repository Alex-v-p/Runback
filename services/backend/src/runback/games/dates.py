"""When a recording was made, from names only.

The result is a local date and time exactly as written: no time zone, never converted. A file's modified
time is not a clue at all, and a container's creation time is listed but never used: re-encoding
changes it.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from runback.core.db import Json
from runback.games.models import DateOrigin, DatePrecision

DateState = Literal["known", "conflict", "none"]
ClueSource = Literal["file_name", "year_folder", "container"]

MIN_YEAR = 1980
MAX_YEAR = 2099

SEPARATED_DATE = re.compile(
    r"(?<!\d)(\d{4})([-_. ])(\d{2})\2(\d{2})"
    r"(?:(?:\s*[-_T]\s*|\s+|\.)(\d{2})[-_.:h ](\d{2})(?:[-_.:m ](\d{2}))?)?(?!\d)"
)
COMPACT_DATE = re.compile(r"(?<!\d)(\d{4})(\d{2})(\d{2})(?:[-_T ]?(\d{2})(\d{2})(\d{2})?)?(?!\d)")


@dataclass(frozen=True)
class DateClue:
    source: ClueSource
    value: datetime
    precision: DatePrecision
    # Where it was read: the file name, the year folder or the metadata field.
    text: str

    def as_json(self) -> Json:
        return {
            "source": self.source,
            "value": self.value.isoformat(),
            "precision": self.precision,
            "text": self.text,
        }


@dataclass(frozen=True)
class DateReading:
    state: DateState
    value: datetime | None = None
    precision: DatePrecision | None = None
    origin: DateOrigin | None = None
    clues: list[DateClue] = field(default_factory=list)

    def evidence(self) -> Json:
        return {"state": self.state, "clues": [clue.as_json() for clue in self.clues]}


def dates_in_name(name: str) -> list[DateClue]:
    """Every full date in the name, in the order written. An impossible date or time is no clue."""
    found: dict[int, DateClue] = {}

    for pattern in (SEPARATED_DATE, COMPACT_DATE):
        for match in pattern.finditer(name):
            groups = [group for group in match.groups() if group is None or group.isdecimal()]
            clue = _clue(name, groups)

            if clue is not None:
                found.setdefault(match.start(), clue)

    return [found[position] for position in sorted(found)]


def read_dates(
    names: Iterable[str], folder_years: Iterable[int], container_times: Iterable[datetime] = ()
) -> DateReading:
    """Combines the clues of all files of one recording. Clues that disagree give no date at all."""
    name_clues = list(dict.fromkeys(clue for name in sorted(set(names)) for clue in dates_in_name(name)))
    years = sorted(set(folder_years))
    year_clues = [DateClue("year_folder", datetime(year, 1, 1), "year", str(year)) for year in years]
    container_clues = [
        DateClue("container", value, "second", "creation_time") for value in sorted(set(container_times))
    ]
    clues = [*name_clues, *year_clues, *container_clues]

    if not name_clues and not year_clues:
        return DateReading("none", clues=clues)

    if name_clues:
        # The same day with and without a time agrees; the time makes it more precise.
        best = max(name_clues, key=lambda clue: _precision_rank(clue.precision))
        agree = all(_agrees(clue, best) for clue in name_clues)

        if not agree or (years and years != [best.value.year]):
            return DateReading("conflict", clues=clues)

        return DateReading("known", best.value, best.precision, "file_name", clues)

    if len(years) > 1:
        return DateReading("conflict", clues=clues)

    return DateReading("known", year_clues[0].value, "year", "year_folder", clues)


def _clue(name: str, groups: list[str | None]) -> DateClue | None:
    year, month, day, hour, minute, second = (None if group is None else int(group) for group in groups)

    if year is None or month is None or day is None or not MIN_YEAR <= year <= MAX_YEAR:
        return None

    try:
        date = datetime(year, month, day)
    except ValueError:
        return None

    if hour is None or minute is None:
        return DateClue("file_name", date, "day", name)

    try:
        moment = date.replace(hour=hour, minute=minute, second=second or 0)
    except ValueError:
        return DateClue("file_name", date, "day", name)

    return DateClue("file_name", moment, "minute" if second is None else "second", name)


def _agrees(clue: DateClue, best: DateClue) -> bool:
    if clue.precision == "day" or best.precision == "day":
        return clue.value.date() == best.value.date()

    if clue.precision == "minute" or best.precision == "minute":
        return clue.value.replace(second=0) == best.value.replace(second=0)

    return clue.value == best.value


def _precision_rank(precision: DatePrecision) -> int:
    ranks: tuple[DatePrecision, ...] = ("year", "month", "day", "minute", "second")
    return ranks.index(precision)
