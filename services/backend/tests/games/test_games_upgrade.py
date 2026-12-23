"""Upgrading a library that was filled before the games slice had its own columns."""

from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import NullPool, create_engine, text

from tests.conftest import BACKEND_ROOT, DatabaseServer


def test_recordings_and_corrections_survive_the_upgrade(database_server: DatabaseServer):
    name = database_server.create()
    engine = create_engine(database_server.url(name), poolclass=NullPool)
    config = Config(BACKEND_ROOT / "alembic.ini")
    recording_id = uuid4()

    try:
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "0001")
            connection.execute(
                text(
                    "INSERT INTO recording (id, title, origin, created_at, updated_at)"
                    " VALUES (:id, 'My take', 'owner', now(), now())"
                ),
                {"id": recording_id},
            )
            connection.execute(
                text(
                    "INSERT INTO game_rule (id, scope, recording_id, created_at)"
                    " VALUES (:rule_id, 'recording', :id, now())"
                ),
                {"rule_id": uuid4(), "id": recording_id},
            )
            connection.commit()
            command.upgrade(config, "head")

            recordings = connection.execute(text("SELECT id, title, reviewed_at FROM recording")).all()
            rules = connection.execute(text("SELECT recording_id, content_id FROM game_rule")).all()

        # Nothing was reviewed yet, so it is still listed as new.
        assert recordings == [(recording_id, "My take", None)]
        assert rules == [(recording_id, None)]
    finally:
        engine.dispose()
        database_server.drop(name)
