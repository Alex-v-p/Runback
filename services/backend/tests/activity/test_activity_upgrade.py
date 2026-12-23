from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, NullPool, create_engine, text

from tests.conftest import BACKEND_ROOT, DatabaseServer


def test_the_upgrade_keeps_existing_history(database_server: DatabaseServer):
    name = database_server.create()
    engine: Engine = create_engine(database_server.url(name), poolclass=NullPool)
    config = Config(BACKEND_ROOT / "alembic.ini")

    with engine.connect() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0001")
        connection.execute(
            text(
                "INSERT INTO activity_event (id, occurred_at, actor_type, action, target_type, outcome,"
                " summary, source) VALUES (gen_random_uuid(), now(), 'owner', 'game.renamed', 'game',"
                " 'succeeded', 'Kept', 'web')"
            )
        )
        connection.commit()
        command.upgrade(config, "head")
        kept = connection.scalars(text("SELECT summary FROM activity_event")).all()

    engine.dispose()
    database_server.drop(name)

    assert kept == ["Kept"]
