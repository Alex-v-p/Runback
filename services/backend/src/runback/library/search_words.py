"""Turning what the owner typed into conditions, and showing where it was found.

Everything typed is taken literally: `%`, `_`, quotes, a leading minus and the word "or" have no
special meaning. Only a part between double quotes is kept together.
"""

import re
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel
from sqlalchemy import ColumnElement, and_, case, false, func, or_

from runback.core.names import name_key
from runback.library.filters import escape_like

TERM = re.compile(r'"([^"]+)"|([^\s"]+)')
MAX_TERMS = 12

# PostgreSQL's trigram index cannot help with anything shorter.
SHORTEST_INDEXED = 3

CONTEXT_CHARACTERS = 90

# What `rank_of` gives a name that does not match; every match ranks lower.
NO_MATCH = 4


class Highlight(BaseModel):
    start: int
    end: int


class Snippet(BaseModel):
    """A piece of plain text. The highlights are character positions in it, end not included."""

    text: str
    highlights: list[Highlight]


@dataclass(frozen=True)
class SearchWords:
    phrase: str
    terms: tuple[str, ...]

    @property
    def is_empty(self) -> bool:
        return not self.phrase

    @property
    def key(self) -> str:
        """The whole text in the form in which names are compared."""
        return name_key(self.phrase) if self.phrase else ""


def read_words(text: str) -> SearchWords:
    phrase = " ".join(text.split())
    terms = [(quoted or word).strip() for quoted, word in TERM.findall(phrase)]

    # A very long text is searched for as a whole and by its first words.
    return SearchWords(phrase, tuple(term for term in terms if term)[:MAX_TERMS])


# ---------------------------------------------------------------- names


def name_matches(column: Any, words: SearchWords) -> ColumnElement[bool]:
    """The whole text somewhere in the name, or every word of it in any order."""
    if not words.key:
        return false()

    whole: ColumnElement[bool] = column.like(_contains(words.key))
    keys = [name_key(term) for term in words.terms]

    if len(keys) < 2:
        return whole

    return or_(whole, and_(*(_word_in_name(column, key) for key in keys)))


def _word_in_name(column: Any, key: str) -> ColumnElement[bool]:
    if key.isascii() and key.isdigit():
        # "2" is not a word of "Session 12", nor of the year 2024.
        return and_(column.like(_contains(key)), column.regexp_match(f"(^|[^0-9]){key}([^0-9]|$)"))

    matches: ColumnElement[bool] = column.like(_contains(key))

    return matches


def name_rank(column: Any, words: SearchWords) -> ColumnElement[int]:
    """0 for the exact name, then names that start with the text, contain it, or have its words."""
    return case(
        (column == words.key, 0),
        (column.like(f"{escape_like(words.key)}%"), 1),
        (column.like(_contains(words.key)), 2),
        else_=3,
    )


def rank_of(key: str, words: SearchWords) -> int:
    """`name_rank` for a name that is already loaded; `NO_MATCH` when it does not match."""
    if key == words.key:
        return 0

    if words.key in key:
        return 1 if key.startswith(words.key) else 2

    terms = [name_key(term) for term in words.terms]

    return 3 if len(terms) > 1 and all(_has_word(key, term) for term in terms) else NO_MATCH


def _has_word(key: str, term: str) -> bool:
    if term.isascii() and term.isdigit():
        return re.search(f"(?<![0-9]){term}(?![0-9])", key) is not None

    return term in key


def _contains(value: str) -> str:
    return f"%{escape_like(value)}%"


# ---------------------------------------------------------------- running text


def text_matches(column: Any, words: SearchWords) -> ColumnElement[bool]:
    """Every word somewhere in the text, also inside other words."""
    if not words.terms:
        return false()

    return and_(*(column.ilike(_contains(term)) for term in words.terms))


def page_matches(search_column: Any, text_column: Any, words: SearchWords) -> ColumnElement[bool]:
    """Whole words through the text index, and parts of words through the trigram index."""
    if not words.terms:
        return false()

    # Quoted, so that nothing in a word works as an operator.
    query = " ".join(f'"{term}"' for term in words.terms)
    whole_words: ColumnElement[bool] = search_column.bool_op("@@")(func.websearch_to_tsquery("simple", query))

    if max(len(term) for term in words.terms) < SHORTEST_INDEXED:
        return whole_words

    return or_(whole_words, text_matches(text_column, words))


def make_snippet(text: str, words: SearchWords) -> Snippet:
    """The surroundings of the best match: the whole text when it is there, else the first word."""
    readable = " ".join(text.split())
    whole = _find(readable, [words.phrase.replace('"', "")])
    found = whole or _find(readable, words.terms)
    start = found[0][0] if found else 0
    end = found[0][1] if found else 0
    first = max(0, start - CONTEXT_CHARACTERS)
    last = min(len(readable), end + CONTEXT_CHARACTERS)

    # Do not start or end in the middle of a word.
    if first > 0:
        first = readable.find(" ", first, start) + 1 or first

    if last < len(readable):
        last_space = readable.rfind(" ", end, last)
        last = last_space if last_space > end else last

    piece = readable[first:last]
    prefix = "…" if first > 0 else ""
    suffix = "…" if last < len(readable) else ""
    highlights = _find(piece, [words.phrase.replace('"', "")]) if whole else _find(piece, words.terms)

    return Snippet(
        text=f"{prefix}{piece}{suffix}",
        highlights=[
            Highlight(start=begin + len(prefix), end=finish + len(prefix)) for begin, finish in highlights
        ],
    )


def _find(text: str, terms: Any) -> list[tuple[int, int]]:
    """Every place of any of the terms, in order and without overlaps."""
    # The longest first, so that a word wins from a part of it.
    patterns = [re.escape(term) for term in sorted(terms, key=len, reverse=True) if term]

    if not patterns:
        return []

    return [match.span() for match in re.finditer("|".join(patterns), text, re.IGNORECASE)]
