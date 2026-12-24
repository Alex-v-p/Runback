"""Finding words in the history, and saying where they were found (Y7).

The database compares with `search_text`; the functions here show the place in the original text. Both leave
out capitals, accents and punctuation.
"""

import unicodedata
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent
from runback.core.db import Json

MAX_SEARCH_WORDS = 10
# A shorter word has to be the start of one, as in `activity_pattern`.
SHORTEST_PIECE = 3
REFERENCE_LENGTH = 8
CHARACTERS_AROUND = 30

# The texts of the owner in `changes`, by the name of the field.
TEXT_FIELDS = ("title", "note", "body", "name", "display_name")
# Letters that are not a letter with an accent, as `unaccent` writes them.
OTHER_LETTERS = {"ø": "o", "đ": "d", "ð": "d", "ł": "l", "ı": "i", "æ": "ae", "œ": "oe", "þ": "th", "ħ": "h"}


def search_words(text: str) -> list[str]:
    """What was typed, word by word. Punctuation by itself is no word."""
    # PostgreSQL text cannot hold a NUL, and no stored value has one.
    words = text.replace("\x00", "").split()

    return [word for word in words if fold(word)][:MAX_SEARCH_WORDS]


def has_word(event: type[ActivityEvent], word: str) -> ColumnElement[bool]:
    found: ColumnElement[bool] = event.search_text.like(func.activity_pattern(word))
    digits = _reference_digits(word)

    if digits is None:
        return found

    return or_(found, func.activity_reference(event.correlation_id) == digits)


def _reference_digits(word: str) -> str | None:
    """The end of the number, when the word is a reference with or without its dash, or the whole number."""
    digits = word.replace("-", "").lower()
    is_number = len(digits) in (REFERENCE_LENGTH, 32) and all(item in "0123456789abcdef" for item in digits)

    return digits[-REFERENCE_LENGTH:] if is_number else None


# ---------------------------------------------------------------- where it was found


def _folded(text: str) -> tuple[str, list[int]]:
    """The text as it is compared, and which character of the original each one comes from."""
    folded = [" "]
    places = [0]

    for place, character in enumerate(text):
        for piece in unicodedata.normalize("NFKD", character).casefold():
            if unicodedata.combining(piece):
                continue

            for letter in OTHER_LETTERS.get(piece, piece):
                if letter.isalnum():
                    folded.append(letter)
                    places.append(place)
                elif folded[-1] != " ":
                    folded.append(" ")
                    places.append(place)

    return "".join(folded), places


def fold(text: str) -> str:
    return _folded(text)[0].strip()


def _find(word: str, text: str) -> tuple[int, int] | None:
    """The first and last character of the word in the original text."""
    wanted = fold(word)
    is_start = len(wanted) < SHORTEST_PIECE
    folded, places = _folded(text)
    found = folded.find(f" {wanted}" if is_start else wanted)

    if not wanted or found < 0:
        return None

    first = found + is_start

    return places[first], places[first + len(wanted) - 1]


def first_hidden_word(shown: str, words: Sequence[str]) -> str | None:
    """The first word that the two lines of the entry don't show already."""
    return next((word for word in words if _find(word, shown) is None), None)


def parts_with_word(db: Session, task_ids: Sequence[UUID], word: str) -> dict[UUID, tuple[str, int]]:
    """Per task: the first part with the word in its name, and how many there are."""
    query = (
        select(
            ActivityEvent.parent_event_id,
            func.min(ActivityEvent.target_label),
            func.count(),
        )
        .where(
            ActivityEvent.parent_event_id.in_(task_ids),
            func.concat(" ", func.activity_fold(ActivityEvent.target_label)).like(
                func.activity_pattern(word)
            ),
        )
        .group_by(ActivityEvent.parent_event_id)
    )

    return {task_id: (name, count) for task_id, name, count in db.execute(query) if task_id and name}


def place_of(
    event: ActivityEvent, word: str, reference: str | None, parts: tuple[str, int] | None
) -> str | None:
    """Where the word stands, in the order of Y7: a text before or after, a file under the line, a name of
    then, a folder, the reference.
    """
    for text in _owner_texts(event.changes):
        if found := _find(word, text):
            return _piece(text, *found)

    if parts is not None:
        name, count = parts

        return f"With {name} and {count - 1} more that fit." if count > 1 else f"With {name}."

    for name in _names(event):
        if _find(word, name):
            return f"With {name}."

    if place := _folder(event.context or {}, word):
        return place

    if event.device_label and _find(word, event.device_label):
        return f"On {event.device_label}."

    if reference and _reference_digits(word) == reference.replace("-", ""):
        return f"Reference {reference}."

    if found := _find(word, event.summary):
        return _piece(event.summary, *found)

    return None


def _owner_texts(changes: Json | None) -> list[str]:
    return [
        text
        for name, change in (changes or {}).items()
        if name.rpartition(".")[2] in TEXT_FIELDS and isinstance(change, dict)
        for text in (change.get("before"), change.get("after"))
        if isinstance(text, str)
    ]


def _names(event: ActivityEvent) -> list[str]:
    """All names of then but those of the place on the NAS. The same fields as in `activity_search_text`."""
    context = event.context or {}
    facts = event.facts or {}
    rows = [
        *(context.get(key) for key in ("file", "recording", "game", "playthrough")),
        *context.get("earlier_games", []),
        *(facts.get(key) for key in ("original", "copy", "linked_to", "refused_game")),
        *(row for key in ("earlier_games", "files", "signed_out", "years") for row in facts.get(key, [])),
    ]
    names = [row.get("name") for row in rows if isinstance(row, dict)]

    return [name for name in (event.target_label, *names, *facts.get("names", {}).values()) if name] + (
        [f"“{facts['alias']}”"] if facts.get("alias") else []
    )


def _folder(context: Json, word: str) -> str | None:
    source, year, folder = (context.get(key) or {} for key in ("source", "year", "folder"))

    if not any(_find(word, row.get("name") or "") for row in (source, year, folder)):
        return None

    steps = [source.get("name"), *(folder["path"].split("/") if folder.get("path") else [year.get("name")])]

    return f"In {' / '.join(step for step in steps if step)}."


def _piece(text: str, first: int, last: int) -> str:
    start = max(first - CHARACTERS_AROUND, 0)
    end = last + 1 + CHARACTERS_AROUND
    before = "… " if start > 0 else ""
    after = " …" if end < len(text) else ""

    return f"“{before}{text[start:end].strip()}{after}”"
