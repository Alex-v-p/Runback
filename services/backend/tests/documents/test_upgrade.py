"""Upgrading a database that already holds page text."""

from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, NullPool, create_engine, text

from tests.conftest import BACKEND_ROOT

CONTENT_ID = "00000000-0000-7000-8000-000000000001"


@pytest.fixture
def old_database(database_server) -> Iterator[Connection]:
    name = database_server.create()
    engine = create_engine(database_server.url(name), poolclass=NullPool)

    with engine.connect() as connection:
        yield connection

    database_server.drop(name)


def _add_page(connection: Connection, page_id: int, text_source: str) -> None:
    connection.execute(
        text(
            "INSERT INTO document_page (id, content_id, page_number, text, text_source)"
            " VALUES (:id, :content_id, 1, 'copper lantern', :text_source)"
        ),
        {
            "id": f"00000000-0000-7000-8000-00000000010{page_id}",
            "content_id": CONTENT_ID,
            "text_source": text_source,
        },
    )


def test_existing_page_text_survives_and_gets_room_for_a_second_text(old_database):
    config = Config(BACKEND_ROOT / "alembic.ini")
    config.attributes["connection"] = old_database
    command.upgrade(config, "0002_jobs")
    old_database.execute(
        text(
            "INSERT INTO content (id, media_kind, size_bytes, fingerprint, fingerprint_kind, created_at)"
            " VALUES (:id, 'pdf', 1, 'synthetic', 'full', now())"
        ),
        {"id": CONTENT_ID},
    )
    _add_page(old_database, 1, "embedded")
    old_database.commit()

    command.upgrade(config, "b6_text_recognition")
    _add_page(old_database, 2, "ocr")
    old_database.commit()

    command.downgrade(config, "0002_jobs")
    kept = old_database.execute(text("SELECT text_source FROM document_page")).scalars().all()
    assert kept == ["embedded"]
