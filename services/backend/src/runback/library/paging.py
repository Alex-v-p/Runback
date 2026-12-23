"""Keyset pages: each page continues after the last row, so rows that are added or removed in
between never repeat or skip another row.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, and_, literal, or_, tuple_
from sqlalchemy.orm import InstrumentedAttribute

from runback.core.errors import InvalidRequest
from runback.core.pagination import CursorValue, decode_cursor, encode_cursor
from runback.library.inputs import storable_text


@dataclass(frozen=True)
class SortColumn:
    """One column of an ORDER BY. The columns together must identify a row and never be NULL."""

    expression: ColumnElement[Any] | InstrumentedAttribute[Any]
    read: Callable[[Any], Any]
    descending: bool = False


def ordering(columns: Sequence[SortColumn]) -> list[ColumnElement[Any]]:
    return [column.expression.desc() if column.descending else column.expression.asc() for column in columns]


def after(columns: Sequence[SortColumn], values: Sequence[Any]) -> ColumnElement[bool]:
    """The rows that follow the row with these values."""
    bound = [literal(value, column.expression.type) for column, value in zip(columns, values, strict=True)]
    expressions = [column.expression for column in columns]

    if len({column.descending for column in columns}) == 1:
        # A row comparison lets an index start at the right place.
        if columns[0].descending:
            return tuple_(*expressions) < tuple_(*bound)

        return tuple_(*expressions) > tuple_(*bound)

    alternatives = []

    for index, column in enumerate(columns):
        same_so_far = [expressions[i] == bound[i] for i in range(index)]
        further = (
            expressions[index] < bound[index] if column.descending else expressions[index] > bound[index]
        )
        alternatives.append(and_(*same_so_far, further))

    return or_(*alternatives)


def make_cursor(list_name: str, values: Sequence[Any]) -> str:
    """`list_name` names the list and its order, so a cursor cannot be used with another one."""
    return encode_cursor([list_name, *(_plain(value) for value in values)])


def read_cursor(list_name: str, columns: Sequence[SortColumn], cursor: str) -> list[Any]:
    return read_cursor_values(list_name, [column.read for column in columns], cursor)


def read_cursor_values(list_name: str, readers: Sequence[Callable[[Any], Any]], cursor: str) -> list[Any]:
    name, *values = decode_cursor(cursor, length=len(readers) + 1)

    if name != list_name:
        raise _invalid_cursor()

    try:
        return [read(value) for read, value in zip(readers, values, strict=True)]
    except (ValueError, TypeError, AttributeError) as error:
        raise _invalid_cursor() from error


def read_text(value: Any) -> str:
    if not isinstance(value, str) or storable_text(value) != value:
        raise ValueError("not a text")

    return value


def read_integer(value: Any) -> int:
    # To Python, `True` is an integer; to PostgreSQL it is not.
    if isinstance(value, bool) or not isinstance(value, int) or abs(value) >= 2**63:
        raise ValueError("not an integer")

    return int(value)


def read_instant(value: Any) -> datetime:
    instant = datetime.fromisoformat(value)

    # One without a zone cannot be compared with stored times.
    if instant.tzinfo is None:
        raise ValueError("not an instant")

    return instant


def read_flag(value: Any) -> bool:
    if not isinstance(value, bool):
        raise ValueError("not a flag")

    return value


def _plain(value: Any) -> CursorValue:
    if isinstance(value, (datetime, date)):
        return value.isoformat()

    return str(value) if isinstance(value, UUID) else value


def _invalid_cursor() -> InvalidRequest:
    return InvalidRequest("This page link is no longer valid. Open the list again.", code="invalid_cursor")
