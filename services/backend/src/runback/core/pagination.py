"""Cursor pagination: `{items, next_cursor, total?}`."""

import base64
import binascii
import json
from collections.abc import Sequence
from datetime import date, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import Query
from pydantic import BaseModel, TypeAdapter, ValidationError

from runback.core.errors import InvalidRequest

type CursorValue = str | int | float | bool | None
type SortValue = CursorValue | date | datetime | UUID

# What a PostgreSQL bigint can hold.
INTEGER_LIMIT = 2**63

PageLimit = Annotated[int, Query(ge=1, le=200, description="Items per page.")]
PageCursor = Annotated[str | None, Query(max_length=8192, description="`next_cursor` of the last page.")]


class Page[Item](BaseModel):
    items: list[Item]
    next_cursor: str | None = None
    total: int | None = None


def encode_cursor(values: Sequence[CursorValue]) -> str:
    """Packs the sort values of the last item on a page. Clients treat the result as opaque."""
    text = json.dumps(list(values), separators=(",", ":"))

    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def decode_cursor(cursor: str, *, length: int) -> list[CursorValue]:
    """The values given to `encode_cursor`. They come from the client: only pass them as parameters.

    Checks their number only. `decode_list_cursor` also checks the list and the type of each value.
    """
    padding = "=" * (-len(cursor) % 4)

    try:
        values = json.loads(base64.b64decode(cursor + padding, altchars=b"-_", validate=True))
    except (binascii.Error, ValueError, RecursionError) as error:
        raise _invalid_cursor() from error

    if not isinstance(values, list) or len(values) != length:
        raise _invalid_cursor()

    if not all(_fits_database(value) for value in values):
        raise _invalid_cursor()

    return values


def encode_list_cursor(list_name: str, values: Sequence[SortValue]) -> str:
    """A cursor that only works for `list_name`, which names the list and its order: `games:title`."""
    plain = [
        value.isoformat() if isinstance(value, date) else str(value) if isinstance(value, UUID) else value
        for value in values
    ]

    return encode_cursor([list_name, *plain])


def decode_list_cursor(list_name: str, cursor: str, types: Sequence[Any]) -> list[Any]:
    """The values given to `encode_list_cursor`, each checked and converted to its type.

    `types` has one entry per value, for example `[datetime | None, UUID]`. A malformed cursor, or
    one of another list or order, is an invalid request.
    """
    name, *values = decode_cursor(cursor, length=len(types) + 1)

    if name != list_name:
        raise _invalid_cursor()

    try:
        # As JSON: there, strict accepts a date or an id written as text, but no number as text.
        return [
            TypeAdapter(expected).validate_json(json.dumps(value), strict=True)
            for expected, value in zip(types, values, strict=True)
        ]
    except ValidationError as error:
        raise _invalid_cursor() from error


def _fits_database(value: object) -> bool:
    """Whether PostgreSQL can take the value as a parameter. Otherwise the query would fail."""
    if isinstance(value, str):
        # JSON can also hold half a surrogate pair, which has no UTF-8 form.
        return "\0" not in value and not any("\ud800" <= character <= "\udfff" for character in value)

    if isinstance(value, int):
        return -INTEGER_LIMIT <= value < INTEGER_LIMIT

    return value is None or isinstance(value, float)


def _invalid_cursor() -> InvalidRequest:
    return InvalidRequest("This page link is no longer valid. Open the list again.", code="invalid_cursor")
