import pytest

from runback.core.errors import InvalidRequest
from runback.core.pagination import decode_cursor, encode_cursor


def test_a_cursor_gives_its_values_back():
    values = ["session 0210", None, 42, "Pokémon/é"]

    assert decode_cursor(encode_cursor(values), length=4) == values


@pytest.mark.parametrize("cursor", ["", "%%%", "é", "bm90LWpzb24", encode_cursor(["one"]), "W1tdLFtdXQ"])
def test_a_changed_cursor_is_an_invalid_request(cursor: str):
    with pytest.raises(InvalidRequest):
        decode_cursor(cursor, length=2)
