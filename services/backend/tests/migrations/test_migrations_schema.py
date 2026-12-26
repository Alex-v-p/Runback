"""The models and the migrations must describe the same database."""

from collections.abc import Iterator

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Connection, Engine, NullPool, UniqueConstraint, create_engine, text

from runback.core.db import Base

# Autogenerate does not compare CHECK constraints, index conditions or generated columns.
SCHEMA_DETAILS = {
    "constraints": """
        SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid)
        FROM pg_constraint WHERE connamespace = 'public'::regnamespace
    """,
    "indexes": "SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'",
    "columns": """
        SELECT table_name, column_name, data_type, is_nullable, collation_name, generation_expression
        FROM information_schema.columns WHERE table_schema = 'public'
    """,
}


def describe(connection: Connection) -> dict[str, set[tuple[object, ...]]]:
    return {
        name: {tuple(row) for row in connection.execute(text(query)) if row[0] != "alembic_version"}
        for name, query in SCHEMA_DETAILS.items()
    }


@pytest.fixture
def database_from_models(database_server) -> Iterator[Engine]:
    name = database_server.create()
    engine = create_engine(database_server.url(name), poolclass=NullPool)

    with engine.begin() as connection:
        connection.execute(text("CREATE EXTENSION pg_trgm"))
        Base.metadata.create_all(connection)

    yield engine
    database_server.drop(name)


def test_the_migrated_database_equals_the_models(shared_engine: Engine, database_from_models: Engine):
    with shared_engine.connect() as migrated, database_from_models.connect() as modelled:
        assert compare_metadata(MigrationContext.configure(migrated), Base.metadata) == []
        assert describe(migrated) == describe(modelled)


def test_every_foreign_key_has_an_index():
    unindexed = []

    for table in Base.metadata.tables.values():
        unique_constraints = [item for item in table.constraints if isinstance(item, UniqueConstraint)]
        # PostgreSQL makes an index for the primary key and for every unique constraint.
        indexed = [table.primary_key.columns, *(item.columns for item in unique_constraints)]
        # A partial index does not serve the check of the foreign key, which looks at every row.
        indexed += [
            index.columns for index in table.indexes if index.dialect_options["postgresql"]["where"] is None
        ]
        leading_columns = {next(iter(columns)).name for columns in indexed}

        unindexed += [
            f"{table.name}.{key.parent.name}"
            for key in table.foreign_keys
            if key.parent.name not in leading_columns
        ]

    assert unindexed == []
