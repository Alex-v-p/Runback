"""Runs migrations against RUNBACK_DATABASE_URL, or on a connection handed over by a test."""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import Connection

from runback import features  # noqa: F401 (registers every table)
from runback.core.config import get_settings
from runback.core.db import Base, create_database_engine

config = context.config


def run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata)

    with context.begin_transaction():
        context.run_migrations()


provided_connection = config.attributes.get("connection")

if context.is_offline_mode():
    raise SystemExit("Offline migrations are not supported: run them against the database.")

if provided_connection is not None:
    run_migrations(provided_connection)
else:
    if config.config_file_name is not None:
        fileConfig(config.config_file_name, disable_existing_loggers=False)

    engine = create_database_engine(get_settings().database_url.get_secret_value())

    with engine.connect() as connection:
        run_migrations(connection)

    engine.dispose()
