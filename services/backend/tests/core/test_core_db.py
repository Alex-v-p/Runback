import traceback
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from runback.core.db import create_database_engine

# A constant, because a traceback also shows the line of code that failed.
SEARCH_WORDS = "private words"


@pytest.fixture
def engine(committed_database: Engine) -> Iterator[Engine]:
    engine = create_database_engine(committed_database.url.render_as_string(hide_password=False))
    yield engine
    engine.dispose()


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        ("SELECT * FROM no_such_table WHERE name = :word", "no_such_table"),
        # PostgreSQL adds the refused key, which is the value itself.
        ("INSERT INTO app_setting VALUES (:word, '1', now()), (:word, '1', now())", "pk_app_setting"),
    ],
    ids=["parameters", "detail"],
)
def test_a_failing_statement_does_not_repeat_its_values(engine: Engine, statement: str, expected: str):
    with engine.connect() as connection, pytest.raises(DBAPIError) as failure:
        connection.execute(text(statement), {"word": SEARCH_WORDS})

    # The whole traceback, causes included, because that is what the log gets.
    logged = "".join(traceback.format_exception(failure.value))

    assert expected in logged
    assert SEARCH_WORDS not in logged
