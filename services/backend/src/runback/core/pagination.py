"""Cursor pagination: `{items, next_cursor, total?}`."""

import base64
import binascii
import json
from collections.abc import Sequence
from typing import Annotated

from fastapi import Query
from pydantic import BaseModel

from runback.core.errors import InvalidRequest

type CursorValue = str | int | float | bool | None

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
    """The values given to `encode_cursor`. They come from the client: only pass them as parameters."""
    padding = "=" * (-len(cursor) % 4)

    try:
        values = json.loads(base64.b64decode(cursor + padding, altchars=b"-_", validate=True))
    except (binascii.Error, ValueError, RecursionError) as error:
        raise _invalid_cursor() from error

    if not isinstance(values, list) or len(values) != length:
        raise _invalid_cursor()

    if any(isinstance(value, (list, dict)) for value in values):
        raise _invalid_cursor()

    return values


def _invalid_cursor() -> InvalidRequest:
    return InvalidRequest("This page link is no longer valid. Open the list again.", code="invalid_cursor")
