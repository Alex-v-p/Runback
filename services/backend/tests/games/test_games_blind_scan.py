"""Scores game and copy recognition on the blind scan. The answers are read after the work is done.

Run with `-rP` to see the score. Correct, wrong and abstained are three separate numbers: a guess that
happens to be right is worth less than an honest "unknown".
"""

import json
import random
import sys
from collections import Counter
from dataclasses import dataclass
from typing import Any

import pytest
from sqlalchemy import func, select

from runback.core.names import natural_sort_key
from runback.games.models import Game, Recording
from runback.games.pairs import AcceptedPair, accept_pairs
from runback.sources.models import Entry
from tests.conftest import FIXTURES
from tests.games.library import Library

STRUCTURE = FIXTURES / "structure"


@dataclass(frozen=True)
class Answers:
    """The answer key. Only for `score` and assertions, never passed to the app."""

    game_of: dict[str, str]
    pairs: set[tuple[str, str]]


@dataclass(frozen=True)
class Score:
    correct: int
    wrong: int
    abstained: int


def read_answers() -> Answers:
    rows = json.loads((STRUCTURE / "expected.json").read_text(encoding="utf-8"))
    game_of = {row[name]: row["game"] for row in rows for name in ("original", "copy") if row[name]}

    return Answers(game_of, {(row["original"], row["copy"]) for row in rows if row["copy"]})


def score(given: dict[str, str | None], answers: Answers) -> Score:
    assert given.keys() == answers.game_of.keys()
    results = Counter(
        "abstained" if title is None else "correct" if title == answers.game_of[path] else "wrong"
        for path, title in given.items()
    )

    return Score(results["correct"], results["wrong"], results["abstained"])


def scan(library: Library, *, seed: int) -> dict[str, Entry]:
    """Files the listing in a shuffled order, as an unordered directory walk would."""
    listing: list[dict[str, Any]] = json.loads((STRUCTURE / "scan.json").read_text(encoding="utf-8"))
    random.Random(seed).shuffle(listing)

    return {
        item["path"]: library.file(item["path"], seconds=item["probe_duration_s"], source="Loose")
        for item in listing
    }


def report(line: str) -> None:
    sys.stdout.write(f"{line}\n")


def titles(library: Library, files: dict[str, Entry]) -> dict[str, str | None]:
    return {path: library.title(entry) for path, entry in files.items()}


@pytest.fixture
def files(library: Library) -> dict[str, Entry]:
    found = scan(library, seed=7)
    library.refresh()

    return found


def accept_all(library: Library) -> None:
    accept_pairs(library.db, [AcceptedPair(item) for item in library.candidate_ids()])


def test_games_are_right_or_unknown_but_never_wrong(library: Library, files: dict[str, Entry]):
    result = score(titles(library, files), read_answers())
    report(f"blind scan, before any confirmation: {result}")

    # The 43 copies lie in folders with a title; the 77 originals do not.
    assert result == Score(correct=43, wrong=0, abstained=77)


def test_every_copy_is_suggested_and_none_is_confirmed(library: Library, files: dict[str, Entry]):
    found = library.pairs()
    expected = read_answers().pairs
    right, wrong, missed = len(found & expected), len(found - expected), len(expected - found)
    report(f"pairs: {right} right, {wrong} wrong, {missed} missed")

    assert found == expected
    assert library.pairs("accepted") == set()
    assert library.pairs(relation="excerpt") == set()


def test_confirming_the_copies_leaves_one_recording_each(library: Library, files: dict[str, Entry]):
    accept_all(library)

    count = library.db.scalar(select(func.count()).where(Recording.merged_into_id.is_(None)))
    result = score(titles(library, files), read_answers())
    report(f"blind scan, after confirming the copies: {result}")

    assert count == 77
    assert result == Score(correct=86, wrong=0, abstained=34)


def test_another_order_and_a_second_run_change_nothing(library: Library, files: dict[str, Entry]):
    accept_all(library)
    before = {path: library.recording(entry).id for path, entry in files.items()}
    games = titles(library, files)

    again = library.refresh()

    assert (again.entries, again.recordings, again.new_games, again.new_copy_suggestions) == ({}, {}, [], 0)
    assert {path: library.recording(entry).id for path, entry in files.items()} == before
    assert titles(library, files) == games


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_the_result_does_not_depend_on_the_order_of_the_listing(library: Library, seed: int):
    files = scan(library, seed=seed)
    library.refresh()
    answers = read_answers()

    assert score(titles(library, files), answers) == Score(correct=43, wrong=0, abstained=77)
    assert library.pairs() == answers.pairs


def test_the_score_does_not_depend_on_the_names_in_this_listing(library: Library):
    """The same files under made-up folder names: a rule that knows a folder or a game would fail."""
    listing = json.loads((STRUCTURE / "scan.json").read_text(encoding="utf-8"))
    folders = sorted({part for item in listing for part in item["path"].split("/")[:-1]})
    other_name = {folder: f"Zq{chr(97 + index)}rk" for index, folder in enumerate(folders)}
    files: dict[str, Entry] = {}

    for item in listing:
        *parents, name = item["path"].split("/")
        path = "/".join([*(other_name[parent] for parent in parents), name])
        files[item["path"]] = library.file(path, seconds=item["probe_duration_s"], source="Loose")

    library.refresh()
    answers = read_answers()
    renamed = Answers({path: other_name.get(game, game) for path, game in answers.game_of.items()}, set())

    assert score(titles(library, files), renamed) == Score(correct=43, wrong=0, abstained=77)


def test_numbered_files_sort_by_number(files: dict[str, Entry]):
    names = sorted((path for path in files if path.startswith("Vice/")), key=natural_sort_key)

    assert names[8:11] == [f"Vice/Vice_Session_{number}.mp4" for number in (9, 10, 11)]


def test_the_score_catches_a_shortcut_for_a_whole_folder(library: Library, files: dict[str, Entry]):
    """Giving a mixed folder the title of most of its files looks good, but must count as wrong."""
    answers = read_answers()
    given = titles(library, files)
    folder = "Vice/"
    commonest, _ = Counter(
        title for path, title in answers.game_of.items() if path.startswith(folder)
    ).most_common(1)[0]
    shortcut = {path: commonest if path.startswith(folder) else title for path, title in given.items()}

    assert score(shortcut, answers).wrong == 3


def test_a_mixed_folder_says_nothing_about_its_other_files(library: Library, files: dict[str, Entry]):
    """The app does not take that shortcut either: not from neighbours, not after confirming them."""
    accept_all(library)
    unpaired = [path for path in files if path.startswith("Vice/") and library.title(files[path]) is None]
    game_titles = set(library.db.scalars(select(Game.title)))

    assert len(unpaired) == 24
    assert all(not game_titles & set(library.candidates(files[path])) for path in unpaired)
