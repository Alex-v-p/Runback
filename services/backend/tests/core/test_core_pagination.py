from datetime import UTC, date, datetime
from uuid import UUID

import pytest

from runback.core.errors import InvalidRequest
from runback.core.pagination import (
    decode_cursor,
    decode_list_cursor,
    encode_cursor,
    encode_list_cursor,
)


def test_a_cursor_gives_its_values_back():
    values = ["session 0210", None, 42, "Pokémon/é"]

    assert decode_cursor(encode_cursor(values), length=4) == values


@pytest.mark.parametrize("cursor", ["", "%%%", "é", "bm90LWpzb24", encode_cursor(["one"]), "W1tdLFtdXQ"])
def test_a_changed_cursor_is_an_invalid_request(cursor: str):
    with pytest.raises(InvalidRequest):
        decode_cursor(cursor, length=2)


@pytest.mark.parametrize("value", ["a\0b", "\ud800", 2**63])
def test_a_value_that_postgresql_cannot_hold_is_an_invalid_request(value: str | int):
    with pytest.raises(InvalidRequest):
        decode_cursor(encode_cursor([value]), length=1)


ITEM_ID = UUID("0198c0de-0000-7000-8000-000000000001")


def test_a_list_cursor_gives_its_values_back_with_their_types():
    values = [datetime(2024, 5, 1, 20, 30, tzinfo=UTC), None, date(2024, 5, 1), 7, "Terraria run", ITEM_ID]
    types = [datetime, datetime | None, date, int, str, UUID]

    assert decode_list_cursor("games:date", encode_list_cursor("games:date", values), types) == values


@pytest.mark.parametrize(
    "cursor",
    [
        encode_list_cursor("games:title", ["2024-05-01T20:30:00Z", ITEM_ID]),
        encode_list_cursor("games:date", ["Terraria run", ITEM_ID]),
        encode_list_cursor("games:date", ["2024-05-01T20:30:00Z", "not an id"]),
        encode_list_cursor("games:date", [None, ITEM_ID]),
        encode_list_cursor("games:date", ["2024-05-01T20:30:00Z"]),
        encode_cursor(["2024-05-01T20:30:00Z", str(ITEM_ID)]),
        "%%%",
    ],
    ids=["other order", "text as date", "text as id", "missing value", "too short", "no name", "garbage"],
)
def test_a_cursor_that_does_not_fit_the_list_is_an_invalid_request(cursor: str):
    with pytest.raises(InvalidRequest) as refusal:
        decode_list_cursor("games:date", cursor, [datetime, UUID])

    assert refusal.value.status == 400
    assert refusal.value.code == "invalid_cursor"
