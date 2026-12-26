"""Filled databases of an earlier state, for the tests that upgrade them."""

from collections.abc import Callable, Iterator
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import NullPool, create_engine

from tests.conftest import DatabaseServer
from tests.migrations.test_migrations_design_records import NOW, OldDatabase

# What the revisions since 0003 fill in themselves, for rows that are written after them.
FILLED_SINCE: dict[str, dict[str, Any]] = {
    "recording": {"place_by_owner": False, "ever_started": False, "ever_finished": False},
    "bookmark": {"funny": False},
    "game": {"playthroughs_version": 1},
    "game_rule": {"answer": "chosen", "changed_at": NOW, "version": 1},
    "rendition": {"played_ms": 0},
    "derived_asset": {"number": 1, "is_chosen": True},
    "scan_run": {"tries": 0},
}

type Open = Callable[[str], OldDatabase]


class FilledDatabase(OldDatabase):
    """Also fills in the columns that a later revision added."""

    def add(self, table: str, **values: Any) -> UUID:
        known = self._tables.tables[table].columns
        since = {name: value for name, value in FILLED_SINCE.get(table, {}).items() if name in known}

        return super().add(table, **{**since, **values})


@pytest.fixture
def open_at(database_server: DatabaseServer) -> Iterator[Open]:
    name = database_server.create()
    engine = create_engine(database_server.url(name), poolclass=NullPool)

    with engine.connect() as connection:
        yield lambda revision: FilledDatabase(connection, revision)

    engine.dispose()
    database_server.drop(name)
