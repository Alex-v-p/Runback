"""Revision 0002_possible_moves on a database that already holds suggestions."""

from alembic import command
from alembic.config import Config
from sqlalchemy import NullPool, create_engine, text

from tests.conftest import BACKEND_ROOT


def test_existing_suggestions_survive_the_upgrade(database_server):
    name = database_server.create()
    engine = create_engine(database_server.url(name), poolclass=NullPool)

    try:
        with engine.connect() as connection:
            config = Config(BACKEND_ROOT / "alembic.ini")
            config.attributes["connection"] = connection
            command.upgrade(config, "0002_media_details")

            for number in (1, 2):
                connection.execute(
                    text(
                        "INSERT INTO content (id, media_kind, size_bytes, fingerprint, fingerprint_kind,"
                        " created_at) VALUES (cast(:id AS uuid), 'video', 1, 'f', 'sampled', now())"
                    ),
                    {"id": f"00000000-0000-7000-8000-00000000000{number}"},
                )

            connection.execute(
                text(
                    "INSERT INTO content_match (id, content_id, other_content_id, reason, state, created_at)"
                    " SELECT gen_random_uuid(), min(id::text)::uuid, max(id::text)::uuid,"
                    " 'possible_duplicate', 'rejected', now() FROM content"
                )
            )
            connection.commit()
            command.upgrade(config, "0002_possible_moves")

            rows = connection.execute(text("SELECT state, entry_id, other_entry_id FROM content_match")).all()
            assert [tuple(row) for row in rows] == [("rejected", None, None)]
    finally:
        engine.dispose()
        database_server.drop(name)
