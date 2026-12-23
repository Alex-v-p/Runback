"""Pure rules about names: titles, dates and lookalikes. No database."""

from datetime import datetime

import pytest

from runback.games.dates import dates_in_name, read_dates
from runback.games.refresh import matches_pattern
from runback.games.titles import (
    is_container_name,
    is_run_name,
    preferred_spelling,
    relation_by_abbreviation,
    titles_in_file_name,
)

# ---------------------------------------------------------------- titles


@pytest.mark.parametrize(
    ("short", "full", "expected"),
    [
        ("LRS4", "Long River Stories IV", "initials"),
        ("LRS", "Long River Stories IV", None),
        ("LRS5", "Long River Stories IV", None),
        ("Long River Stories 4", "Long River Stories IV", "numeral"),
        ("Long River", "Long River Stories", None),
        ("LR", "Long River", None),
        ("Long River", "long-river", None),
    ],
)
def test_only_initials_and_numerals_relate_two_titles(short: str, full: str, expected: str | None):
    assert relation_by_abbreviation(short, full) == expected


def test_folders_for_a_kind_of_file_are_not_titles():
    assert all(map(is_container_name, ["Screenshots", "raw footage", "Clips 2", "2024", "Exports"]))
    assert not any(map(is_container_name, ["Clip Hunter", "1942 Skies", "Peak"]))


def test_runs_are_recognised_by_a_short_name():
    assert all(map(is_run_name, ["Run A", "World 2", "Second attempt", "run_3"]))
    assert not any(map(is_run_name, ["World of Rivers", "Runner", "Images"]))


def test_the_shown_spelling_does_not_depend_on_the_order():
    assert preferred_spelling({"moonink": 5, "MoonInk": 2, "Moon Ink": 1}) == "Moon Ink"
    assert preferred_spelling({"moonink": 5, "Moonink": 1}) == "Moonink"


def test_a_title_inside_a_longer_title_is_not_a_second_hit():
    found = titles_in_file_name("clip_MoonInkDeluxe_01", ["moonink", "mooninkdeluxe", "peak"])

    assert found == {"mooninkdeluxe"}


@pytest.mark.parametrize(
    ("name", "pattern", "expected"),
    [
        ("Moon Ink 04.mp4", "moonink", True),
        ("Moon Ink 04.mp4", "moon*", True),
        ("Moon Ink 04.mp4", "ink*", False),
        ("Moon [a] 04.mp4", "moon [a] ??.mp4", True),
    ],
)
def test_patterns(name: str, pattern: str, expected: bool):
    assert matches_pattern(name, pattern) is expected


# ---------------------------------------------------------------- dates


@pytest.mark.parametrize(
    ("name", "value", "precision"),
    [
        ("2024-01-01 00-30-00", datetime(2024, 1, 1, 0, 30), "second"),
        ("2024-03-31 02-30-00", datetime(2024, 3, 31, 2, 30), "second"),
        ("Moon Ink 2024.12.31 - 23.30.05.12", datetime(2024, 12, 31, 23, 30, 5), "second"),
        ("moon_20240607_0809", datetime(2024, 6, 7, 8, 9), "minute"),
        ("clip 2024_06_07", datetime(2024, 6, 7), "day"),
        ("2024-06-07 99-00-00", datetime(2024, 6, 7), "day"),
    ],
)
def test_a_date_in_a_name_is_read_as_written(name: str, value: datetime, precision: str):
    (clue,) = dates_in_name(name)

    assert (clue.value, clue.precision) == (value, precision)


@pytest.mark.parametrize("name", ["Session 12", "20241399", "99999999", "take_009", "123456789012345"])
def test_other_numbers_are_not_dates(name: str):
    assert dates_in_name(name) == []


def test_a_clear_date_in_the_name_goes_before_the_year_folder():
    reading = read_dates(["2024-06-07 08-09-10"], [2024])

    assert (reading.state, reading.origin) == ("known", "file_name")


def test_the_year_folder_gives_only_a_year():
    reading = read_dates(["Session 2"], [2024], [datetime(2019, 5, 5)])

    assert (reading.value, reading.precision, reading.origin) == (datetime(2024, 1, 1), "year", "year_folder")
    assert [clue.source for clue in reading.clues] == ["year_folder", "container"]


@pytest.mark.parametrize(
    ("names", "years"),
    [
        (["2023-12-31 20-00-00"], [2024]),
        (["take200102031425.recovered-20010405"], []),
        (["Session 2"], [2024, 2025]),
    ],
    ids=["other year folder", "two dates in one name", "two year folders"],
)
def test_clues_that_disagree_give_no_date(names: list[str], years: list[int]):
    reading = read_dates(names, years)

    assert (reading.state, reading.value) == ("conflict", None)
    assert reading.clues


def test_a_container_time_alone_is_no_date():
    assert read_dates(["Session 2"], [], [datetime(2019, 5, 5)]).state == "none"
