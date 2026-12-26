"""Upgrading a filled database to the records that the screens of the first milestone need."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, MetaData, NullPool, create_engine, text
from sqlalchemy.exc import IntegrityError

from tests.conftest import BACKEND_ROOT, DatabaseServer

BEFORE = "b6_reader_warnings"
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
TIMES = ("created_at", "updated_at", "dismissed_at", "first_seen_at", "last_seen_at")


class OldDatabase:
    """Rows as they were before, written without the models of today."""

    def __init__(self, connection: Connection, revision: str = BEFORE) -> None:
        self.connection = connection
        self.config = Config(BACKEND_ROOT / "alembic.ini")
        self.config.attributes["connection"] = connection
        command.upgrade(self.config, revision)
        self._tables = MetaData()
        self._tables.reflect(connection)

    def add(self, table: str, **values: Any) -> UUID:
        """Fills in the id and the times, and returns the id."""
        columns = self._tables.tables[table].columns
        row: dict[str, Any] = {"id": uuid4()} if "id" in columns else {}

        for name in (
            "created_at",
            "updated_at",
            "opened_at",
            "dismissed_at",
            "first_seen_at",
            "last_seen_at",
        ):
            if name in columns and not columns[name].nullable:
                row[name] = NOW

        # The oldest revisions lack some columns, which only matters when there is something to put in them.
        row |= {name: value for name, value in values.items() if name in columns or value is not None}
        self.connection.execute(self._tables.tables[table].insert().values(row))

        return row.get("id") or uuid4()

    def upgrade(self) -> None:
        self.connection.commit()
        command.upgrade(self.config, "head")

    def row(self, table: str, row_id: UUID, key: str = "id") -> Any:
        return self.connection.execute(
            text(f"SELECT * FROM {table} WHERE {key} = :id"),
            {"id": row_id},
        ).one()

    # ---- what the tests need more than once

    def source(self, name: str = "Recordings", **values: Any) -> UUID:
        return self.add(
            "source",
            **{
                "key": name,
                "display_name": name,
                "root_path": name,
                "origin": "demo",
                "enabled": True,
                "health": "healthy",
                **values,
            },
        )

    def file(self, source_id: UUID, path: str) -> tuple[UUID, UUID]:
        """The entry and the content of a video."""
        dataset_id = self.connection.scalar(
            text("SELECT id FROM dataset WHERE source_id = :id"), {"id": source_id}
        ) or self.add(
            "dataset",
            source_id=source_id,
            relative_path="",
            display_name="Recordings",
            health="healthy",
            generation=1,
        )
        content_id = self.add(
            "content", media_kind="video", size_bytes=1, fingerprint=path, fingerprint_kind="full"
        )
        entry_id = self.add(
            "entry",
            source_id=source_id,
            dataset_id=dataset_id,
            kind="file",
            name=path,
            relative_path=path,
            name_key=path,
            sort_key=path,
            depth=1,
            media_kind="video",
            presence="present",
            access="ok",
            stability="stable",
            content_id=content_id,
            last_seen_generation=1,
        )

        return entry_id, content_id

    def recording(self, content_id: UUID, home_recording_id: UUID | None = None, **values: Any) -> UUID:
        recording_id = values.pop("shown_in", None) or self.add("recording", origin="suggested", **values)
        self.add(
            "rendition",
            recording_id=recording_id,
            content_id=content_id,
            home_recording_id=home_recording_id,
            role="copy" if home_recording_id else "original",
            part_index=0,
            alignment="verified",
            link_state="accepted",
        )

        return recording_id

    def event(self, action: str, **values: Any) -> UUID:
        return self.add(
            "activity_event",
            **{
                "occurred_at": NOW,
                "actor_type": "owner",
                "action": action,
                "target_type": "library",
                "outcome": "succeeded",
                "summary": action,
                "source": "library",
                **values,
            },
        )


@pytest.fixture
def old(database_server: DatabaseServer) -> Iterator[OldDatabase]:
    name = database_server.create()
    engine = create_engine(database_server.url(name), poolclass=NullPool)

    with engine.connect() as connection:
        yield OldDatabase(connection)

    engine.dispose()
    database_server.drop(name)


def test_there_is_one_head():
    heads = ScriptDirectory.from_config(Config(BACKEND_ROOT / "alembic.ini")).get_heads()

    assert len(heads) == 1


def test_a_recording_with_a_place_was_started_and_so_were_those_joined_with_it(old: OldDatabase):
    source_id = old.source()
    _, original = old.file(source_id, "a.mp4")
    _, copy = old.file(source_id, "a small.mp4")
    _, untouched = old.file(source_id, "b.mp4")
    shown = old.recording(original)
    joined = old.add("recording", origin="suggested", merged_into_id=shown)
    old.recording(copy, home_recording_id=joined, shown_in=shown)
    never = old.recording(untouched)
    # Two seconds, in the original only.
    old.add("playback_position", content_id=original, position_ms=2000, finished=False, updated_at=NOW)

    old.upgrade()

    assert old.row("recording", shown).ever_started is True
    # Taken apart again, nobody knows which file was watched. A doubt hides a note and spoils nothing.
    assert old.row("recording", joined).ever_started is True
    assert old.row("recording", never).ever_started is False
    assert old.row("playback_position", original, "content_id").furthest_ms == 2000


def test_only_a_review_that_says_so_was_a_confirmation(old: OldDatabase):
    game_id = old.add("game", title="Hades", title_key="hades", origin="suggested")
    recording_id = old.add("recording", origin="suggested")
    confirmed, corrected, by_folder, not_a_game = (
        old.add("game_rule", scope=scope, recording_id=recording_id, game_id=game)
        for scope, game in (
            ("recording", game_id),
            ("recording", game_id),
            ("folder", game_id),
            ("recording", None),
        )
    )

    for rule_id, word in ((confirmed, "confirmed"), (corrected, "corrected")):
        old.event(
            "recordings.reviewed",
            summary=f"“run, confirmed.mp4” is “Hades”, {word}.",
            changes={f"game_rule:{rule_id}.active": {"before": False, "after": True}},
        )

    old.upgrade()

    assert old.row("game_rule", confirmed).answer == "confirmed"
    assert [old.row("game_rule", item).answer for item in (corrected, by_folder, not_a_game)] == [
        "chosen"
    ] * 3
    assert old.row("game_rule", not_a_game).no_game == "not_a_game"
    assert old.row("game_rule", confirmed).no_game is None


def test_a_date_of_the_owner_stays_chosen_with_the_time_of_that_answer(old: OldDatabase):
    recording_id = old.add(
        "recording",
        origin="suggested",
        recorded_local=datetime(2024, 3, 14),
        recorded_precision="day",
        recorded_origin="owner",
    )
    from_its_name = old.add("recording", origin="suggested", recorded_origin="file_name")
    answered_at = NOW - timedelta(days=3)
    old.event(
        "recording.date_set", target_type="recording", target_id=str(recording_id), occurred_at=answered_at
    )

    old.upgrade()

    row = old.row("recording", recording_id)
    assert (row.date_answer, row.date_answered_at) == ("chosen", answered_at)
    assert old.row("recording", from_its_name).date_answer is None


def test_files_that_were_there_are_not_new_but_answers_are_kept(old: OldDatabase):
    source_id = old.source()
    entry_id, content_id = old.file(source_id, "answered.mp4")
    _, other_content_id = old.file(source_id, "open.mp4")
    old.recording(content_id, reviewed_at=NOW)
    old.recording(other_content_id)

    old.upgrade()

    rows = old.connection.execute(text("SELECT entry_id, content_id, answered_at FROM new_file")).all()
    assert [tuple(row) for row in rows] == [(entry_id, content_id, NOW)]


def test_an_order_of_the_owner_stays_and_an_old_playthrough_says_why_it_went(old: OldDatabase):
    game_id = old.add("game", title="Hades", title_key="hades", origin="suggested")

    def playthrough(**values: Any) -> UUID:
        return old.add(
            "playthrough", **{"game_id": game_id, "title": "Run", "position": 0, "origin": "owner", **values}
        )

    ordered, by_date = playthrough(), playthrough()
    old.add("recording", origin="suggested", playthrough_id=ordered, playthrough_origin="owner", position=1)
    ungrouped, emptied, unknown = (playthrough(removed_at=NOW) for _ in range(3))
    went = {"active": {"before": True, "after": False}}

    for action, item in (("playthroughs.organised", ungrouped), ("game.corrected", emptied)):
        old.event(action, target_type="playthrough", target_id=str(item), changes=went)

    old.upgrade()

    assert old.row("playthrough", ordered).order_mode == "by_hand"
    assert old.row("playthrough", by_date).order_mode == "by_time"
    assert [
        old.row("playthrough", item).closed_reason for item in (ungrouped, emptied, unknown, ordered)
    ] == [
        "ungrouped",
        "other_game",
        None,
        None,
    ]


def test_source_keys_come_from_the_names_and_stay_different(old: OldDatabase):
    names = {
        "Recordings-Archive": "recordings-archive",
        "Old  Recordings (NAS)": "old-recordings-nas",
        "old recordings nas": "old-recordings-nas-2",
        "Files": "files-2",
        "録画": "source-5",
    }
    ids = [
        # The first new key equals the old key of the last source.
        old.source(
            name, created_at=NOW + timedelta(minutes=number), key=f"k{number}" if number < 4 else "files-2"
        )
        for number, name in enumerate(names)
    ]

    old.upgrade()

    assert [old.row("source", source_id).key for source_id in ids] == list(names.values())

    with pytest.raises(IntegrityError):
        old.connection.execute(text("UPDATE source SET root_path = 'same'"))


def test_a_saved_search_gets_its_words_and_place(old: OldDatabase):
    folder_id = str(uuid4())
    search_id = old.add(
        "saved_search",
        name="Boss",
        scope={"folder_id": folder_id},
        filters={"q": "red warden", "year": [2024]},
    )

    old.upgrade()

    row = old.row("saved_search", search_id)
    assert (row.words, row.filters) == ("red warden", {"year": [2024]})
    assert row.place == {"kind": "folder", "id": folder_id}


def test_an_account_that_never_chose_a_theme_keeps_the_present_one(old: OldDatabase):
    old.add("owner", id=1, password_hash="x", password_changed_at=NOW)

    old.upgrade()

    assert old.row("app_setting", "preferences", "key").value == {"theme": "system"}  # type: ignore[arg-type]


def test_marks_links_and_decisions_survive(old: OldDatabase):
    source_id = old.source()
    entry_id, content_id = old.file(source_id, "a.mp4")
    _, copy_id = old.file(source_id, "a copy.mp4")
    recording_id = old.recording(content_id)
    moment_id = old.add(
        "moment", recording_id=recording_id, content_id=content_id, start_ms=5, title="Boss", origin="owner"
    )
    # Two marks on seconds: they have no file of their own, and that is not the same file.
    second_id = old.add(
        "moment", recording_id=recording_id, content_id=content_id, start_ms=9, origin="owner"
    )
    old.add("bookmark", moment_id=second_id)
    old.add("bookmark", entry_id=entry_id, content_id=content_id)
    kept = {
        "bookmark": old.add("bookmark", moment_id=moment_id),
        "note": old.add("note", recording_id=recording_id, body="Remember"),
        "moment": moment_id,
        "copy_candidate": old.add(
            "copy_candidate",
            content_id=content_id,
            other_content_id=copy_id,
            relation="excerpt",
            state="accepted",
        ),
        "companion_link": old.add(
            "companion_link", entry_id=entry_id, recording_id=recording_id, origin="owner", state="accepted"
        ),
    }
    event_id = old.event("game.renamed", summary="Kept")
    game_id = old.add("game", title="Hades", title_key="hades", origin="owner")
    old.add("dismissed_suggestion", key=f"not_game:{recording_id}:{game_id}")
    old.add("dismissed_suggestion", key=f"not_game:{recording_id}:title-abc")

    old.upgrade()

    for table, row_id in kept.items():
        assert old.row(table, row_id) is not None

    assert old.row("copy_candidate", kept["copy_candidate"]).answer_relation == "excerpt"
    assert old.row("moment", moment_id).funny is False
    assert old.row("refused_game", recording_id, "recording_id").title == "Hades"
    event = old.row("activity_event", event_id)
    assert (event.summary, event.context, event.marks) == ("Kept", None, None)

    # The history is still append-only, for its new columns as well.
    with pytest.raises(IntegrityError, match="append-only"):
        old.connection.execute(text("UPDATE activity_event SET context = '{}'"))
