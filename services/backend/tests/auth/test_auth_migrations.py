from datetime import UTC, datetime
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import NullPool, create_engine, text

from tests.conftest import BACKEND_ROOT, DatabaseServer


def test_the_upgrade_keeps_the_owner_and_earlier_tries(database_server: DatabaseServer):
    name = database_server.create()
    engine = create_engine(database_server.url(name), poolclass=NullPool)
    config = Config(BACKEND_ROOT / "alembic.ini")
    now = datetime.now(UTC)

    try:
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "0001")
            connection.execute(
                text(
                    "INSERT INTO owner (id, password_hash, password_changed_at, created_at) "
                    "VALUES (1, 'x', :now, :now)"
                ),
                {"now": now},
            )
            connection.execute(
                text(
                    "INSERT INTO login_attempt (id, client_key, attempted_at, succeeded) "
                    "VALUES (:id, 'a', :now, false)"
                ),
                {"id": uuid4(), "now": now},
            )
            connection.commit()

            command.upgrade(config, "0002_auth_known_devices")

            assert connection.scalar(text("SELECT password_hash FROM owner")) == "x"
            assert connection.scalar(text("SELECT purpose FROM login_attempt")) == "sign_in"
    finally:
        engine.dispose()
        database_server.drop(name)
