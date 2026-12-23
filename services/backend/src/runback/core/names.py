"""Comparable forms of file, folder and game names. Only for matching and sorting: the original
name is always what is stored, shown and used to open a file.
"""

import re
import unicodedata

DECIMALS = frozenset("0123456789")
DIGIT_RUN = re.compile(r"([0-9]+)")

# Unicode categories that belong to a word: letters, numbers and the marks written on them.
WORD_CATEGORIES = frozenset("LNM")


def name_key(name: str) -> str:
    """Equal for names that differ only in case, accents, punctuation, separators or leading zeros.

    `Beat Saber`, `BeatSaber` and `beat_saber` share a key; `MarioKart` and `MarioKartWorld` do not.
    """
    folded = _fold(name)
    words = "".join(character if _is_word(character) else " " for character in folded).split()
    key = ""

    for word in words:
        # "Session 1 2" is not "Session 12": keep neighbouring numbers apart.
        if key[-1:] in DECIMALS and word[0] in DECIMALS:
            key += " "

        key += DIGIT_RUN.sub(lambda digits: _strip_zeros(digits.group()), word)

    # A name of punctuation only would otherwise equal every other such name.
    return key or folded.strip()


def natural_sort_key(name: str) -> str:
    """Text that sorts numbers by value (2 before 10) under the "C" collation.

    Every number gets its digit count in front, so a longer number sorts after a shorter one.
    """
    return DIGIT_RUN.sub(lambda digits: _sortable_number(digits.group()), _fold(name))


def _is_word(character: str) -> bool:
    return unicodedata.category(character)[0] in WORD_CATEGORIES


def _sortable_number(digits: str) -> str:
    significant = _strip_zeros(digits)

    return f"{len(significant):03d}{significant}"


def _strip_zeros(digits: str) -> str:
    return digits.lstrip("0") or "0"


def _fold(name: str) -> str:
    # Bytes that are not UTF-8 arrive as lone surrogates, which PostgreSQL cannot store.
    readable = name.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
    decomposed = unicodedata.normalize("NFKD", readable).casefold()
    characters: list[str] = []
    base = ""

    for character in decomposed:
        if not unicodedata.combining(character):
            base = character
            characters.append(character)
        elif not base.isascii():
            # Accents on Latin letters are dropped, but in other scripts a mark is part of the letter.
            characters.append(character)

    return unicodedata.normalize("NFC", "".join(characters))
