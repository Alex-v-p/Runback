"""Upgrading a library that was filled before the games slice had its own columns."""

from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import NullPool, create_engine, text

from runback.core import clock
from tests.conftest import BACKEND_ROOT, DatabaseServer


def test_decisions_survive_the_upgrade(database_server: DatabaseServer):
    name = database_server.create()
    engine = create_engine(database_server.url(name), poolclass=NullPool)
    config = Config(BACKEND_ROOT / "alembic.ini")
    recording_id = uuid4()
    first, second, third = uuid4(), uuid4(), uuid4()
    decided, undecided = uuid4(), uuid4()
    # The first two are one pair in both orders, of which the owner decided one.
    pairs = [
        (uuid4(), first, second, "same_timeline", "suggested", None),
        (decided, second, first, "excerpt", "accepted", clock.now()),
        (undecided, first, third, "same_timeline", "suggested", None),
    ]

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
            connection.execute(
                text(
                    "INSERT INTO content"
                    " (id, media_kind, size_bytes, fingerprint, fingerprint_kind, created_at)"
                    " VALUES (:id, 'video', 1, 'same', 'sampled', now())"
                ),
                [{"id": content_id} for content_id in (first, second, third)],
            )
            connection.execute(
                text(
                    "INSERT INTO copy_candidate"
                    " (id, content_id, other_content_id, relation, state, decided_at)"
                    " VALUES (:id, :content_id, :other_id, :relation, :state, :decided_at)"
                ),
                [
                    dict(
                        zip(
                            ("id", "content_id", "other_id", "relation", "state", "decided_at"),
                            pair,
                            strict=True,
                        )
                    )
                    for pair in pairs
                ],
            )
            connection.commit()
            command.upgrade(config, "head")

            recordings = connection.execute(text("SELECT id, title, reviewed_at FROM recording")).all()
            rules = connection.execute(text("SELECT recording_id, content_id FROM game_rule")).all()
            kept = set(connection.execute(text("SELECT id FROM copy_candidate")).scalars())

        # Nothing was reviewed yet, so it is still listed as new.
        assert recordings == [(recording_id, "My take", None)]
        assert rules == [(recording_id, None)]
        assert kept == {decided, undecided}
    finally:
        engine.dispose()
        database_server.drop(name)
