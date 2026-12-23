"""Input types shared by the library's routes. The limits are the ones agreed with design."""

from typing import Annotated

from pydantic import AfterValidator, Field, StringConstraints

TITLE_LENGTH = 200
NOTE_LENGTH = 10_000
BULK_LIMIT = 500

# The largest integer a browser keeps exact; it also fits PostgreSQL's bigint.
MAX_INTEGER = 2**53 - 1


def storable_text(value: str) -> str:
    """Drops what PostgreSQL cannot store: NUL characters and lone surrogates."""
    return value.replace("\0", "").encode("utf-8", "replace").decode("utf-8")


def _empty_as_none(value: str | None) -> str | None:
    return value or None


Title = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=TITLE_LENGTH), AfterValidator(storable_text)
]
NoteText = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=NOTE_LENGTH), AfterValidator(storable_text)
]

RequiredTitle = Annotated[Title, StringConstraints(min_length=1)]
RequiredNoteText = Annotated[NoteText, StringConstraints(min_length=1)]

# An emptied field means "no title" or "no note".
OptionalTitle = Annotated[Title | None, AfterValidator(_empty_as_none)]
OptionalNoteText = Annotated[NoteText | None, AfterValidator(_empty_as_none)]

Milliseconds = Annotated[int, Field(ge=0, le=MAX_INTEGER)]
PageNumber = Annotated[int, Field(ge=1, le=1_000_000)]

SearchText = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=2000), AfterValidator(storable_text)
]
