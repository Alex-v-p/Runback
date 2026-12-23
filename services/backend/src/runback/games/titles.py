"""What a folder or file name says about a game title. Pure text rules: no game is named here.

A name is only ever a clue. Titles are grouped when `core.names.name_key` is equal; everything weaker,
such as initials, is a suggestion for the owner.
"""

import re
from collections import Counter
from collections.abc import Iterable, Mapping

from runback.core.names import name_key

WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[^\W\d_A-Z]+|\d+|[^\W\d_]+")
YEAR = re.compile(r"(19[89]|20\d)\d")

# Folders with these names hold a kind of file, not a game. Their parent gives the title.
CONTAINER_WORDS = frozenset(
    """
    audio backup backups capture captures clip clips compressed converted copies copy derived docs
    documents downloads edited edits export exports files footage gameplay games highlight highlights
    image images media misc mobile movies note notes old original originals other phone photo photos
    picture pictures raw recording recordings replay replays screenshot screenshots session sessions
    small source sources stream streams temp thumbnail thumbnails tmp unsorted uploads various video
    videos vod vods
    """.split()  # noqa: SIM905 (a list would take a line per word)
)

# "Run A", "World 2", "Second attempt": a part of a game that can be a playthrough.
RUN_WORDS = frozenset(
    {"attempt", "campaign", "character", "playthrough", "restart", "run", "save", "slot", "world"}
)
MAX_RUN_NAME_WORDS = 2

ROMAN_NUMERALS = {
    numeral: value
    for value, numeral in enumerate(
        "i ii iii iv v vi vii viii ix x xi xii xiii xiv xv xvi xvii xviii xix xx".split(),  # noqa: SIM905
        start=1,
    )
}

MIN_INITIALS = 3
# A shorter title turns up inside unrelated file names by accident.
MIN_TITLE_IN_FILE_NAME = 5


def split_words(name: str) -> list[str]:
    """`GrandTheftAuto6-clips` becomes Grand, Theft, Auto, 6, clips."""
    return WORD.findall(name)


def is_container_name(name: str) -> bool:
    words = [word.casefold() for word in split_words(name)]
    letters = [word for word in words if not word.isdecimal()]

    if not letters:
        return not words or YEAR.fullmatch(name.strip()) is not None

    return all(word in CONTAINER_WORDS for word in letters)


def is_run_name(name: str) -> bool:
    words = [word.casefold() for word in split_words(name)]

    if not words or len(words) > MAX_RUN_NAME_WORDS:
        return False

    return words[0] in RUN_WORDS or words[-1] in RUN_WORDS


def preferred_spelling(spellings: Mapping[str, int]) -> str:
    """The title to show for names with one key: separate words first, then capitals, then the commonest.

    Does not depend on the order in which the folders were found.
    """

    def rank(spelling: str) -> tuple[bool, int, int, str]:
        capitals = sum(character.isupper() for character in spelling)
        return " " in spelling, min(capitals, 1), spellings[spelling], spelling

    return max(spellings, key=rank)


def relation_by_abbreviation(short: str, full: str) -> str | None:
    """Why `short` may stand for `full`, or None. Only ever a suggestion.

    Initials with the same number (a Roman numeral counts as its value), or the same words with the
    number written in the other way.
    """
    if name_key(short) == name_key(full):
        return None

    short_words, short_numbers = _words_and_numbers(short)
    full_words, full_numbers = _words_and_numbers(full)

    if short_numbers != full_numbers or not short_words or not full_words:
        return None

    if short_words == full_words:
        return "numeral"

    initials = "".join(word[0] for word in full_words)

    if len(initials) >= MIN_INITIALS and short_words == [initials]:
        return "initials"

    return None


def titles_in_file_name(stem: str, title_keys: Iterable[str]) -> set[str]:
    """The keys of known titles that the file name contains; a title inside a longer hit is left out."""
    key = name_key(stem)
    found = {
        title_key
        for title_key in title_keys
        if len(title_key) >= MIN_TITLE_IN_FILE_NAME and not title_key.isdecimal() and title_key in key
    }

    return {title_key for title_key in found if not any(title_key in other for other in found - {title_key})}


def count_spellings(spellings: Iterable[str]) -> dict[str, dict[str, int]]:
    """Per name key: every spelling and how often it occurs."""
    groups: dict[str, Counter[str]] = {}

    for spelling in spellings:
        groups.setdefault(name_key(spelling), Counter())[spelling] += 1

    return {key: dict(counts) for key, counts in groups.items()}


def _words_and_numbers(name: str) -> tuple[list[str], list[int]]:
    words: list[str] = []
    numbers: list[int] = []

    for index, word in enumerate(split_words(name)):
        folded = word.casefold()

        if folded.isdecimal():
            numbers.append(int(folded))
        elif index > 0 and folded in ROMAN_NUMERALS:
            numbers.append(ROMAN_NUMERALS[folded])
        elif folded not in CONTAINER_WORDS:
            words.append(folded)

    return words, numbers
