"""Upgrading filled databases of each earlier state to what is kept about watching and previews."""

from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import NullPool, create_engine, text
from sqlalchemy.exc import IntegrityError

from tests.conftest import DatabaseServer
from tests.migrations.test_migrations_design_records import NOW, OldDatabase

FIRST = "0001"
SECOND = "0002_possible_moves"
FOURTH = "0004_design_records"
# What 0003 and 0004 fill in themselves, for rows that are written after them.
SINCE_THIRD: dict[str, dict[str, Any]] = {
    "recording": {"place_by_owner": False, "ever_started": False},
    "bookmark": {"funny": False},
    "game": {"playthroughs_version": 1},
    "game_rule": {"answer": "chosen", "changed_at": NOW, "version": 1},
}

type Open = Callable[[str], OldDatabase]


class FilledDatabase(OldDatabase):
    """Also fills in the columns that a later revision added."""

    def add(self, table: str, **values: Any) -> UUID:
        known = self._tables.tables[table].columns
        since = {name: value for name, value in SINCE_THIRD.get(table, {}).items() if name in known}

        return super().add(table, **{**since, **values})


@pytest.fixture
def open_at(database_server: DatabaseServer) -> Iterator[Open]:
    name = database_server.create()
    engine = create_engine(database_server.url(name), poolclass=NullPool)

    with engine.connect() as connection:
        yield lambda revision: FilledDatabase(connection, revision)

    engine.dispose()
    database_server.drop(name)


def add_preview(old: OldDatabase, content_id: UUID, job_state: str, **values: Any) -> UUID:
    job_id = old.add(
        "job",
        kind="media.preview",
        payload={},
        dedupe_key=str(uuid4()),
        state=job_state,
        resource="media",
        priority=1,
        attempts=1,
        max_attempts=3,
        requested_by="owner",
        finished_at=NOW + timedelta(hours=1),
    )

    return old.add(
        "derived_asset",
        **{
            "content_id": content_id,
            "kind": "preview",
            "config_key": "h264-a1",
            "state": "ready",
            "store": "derived",
            "relative_path": "media/preview.mp4",
            "detail": {"job_id": str(job_id), "audio_track": 1},
            **values,
        },
    )


@pytest.mark.parametrize("revision", [FIRST, SECOND, FOURTH])
def test_what_was_finished_stays_known(open_at: Open, revision: str):
    old = open_at(revision)
    source_id = old.source()
    contents = [old.file(source_id, name)[1] for name in ("whole.mp4", "started.mp4", "never.mp4")]
    whole, started, never = (old.recording(content_id) for content_id in contents)
    old.add("playback_position", content_id=contents[0], position_ms=90_000, finished=True, updated_at=NOW)
    old.add("playback_position", content_id=contents[1], position_ms=30_000, finished=False, updated_at=NOW)

    old.upgrade()

    known = [old.row("recording", item) for item in (whole, started, never)]
    assert [row.ever_finished for row in known] == [True, False, False]
    assert [row.ever_started for row in known] == [True, True, False]
    assert old.row("playback_position", contents[1], "content_id").furthest_ms == 30_000
    assert old.row("rendition", contents[0], "content_id").played_ms == 0


@pytest.mark.parametrize("revision", [SECOND, FOURTH])
def test_the_end_of_an_excerpt_only_finishes_the_recording_made_for_it(open_at: Open, revision: str):
    old = open_at(revision)
    source_id = old.source()
    _, whole = old.file(source_id, "whole.mp4")
    _, excerpt = old.file(source_id, "excerpt.mp4")
    shown = old.recording(whole)
    own = old.add("recording", origin="suggested", merged_into_id=shown)
    old.recording(excerpt, home_recording_id=own, shown_in=shown)
    old.add("playback_position", content_id=excerpt, position_ms=9000, finished=True, updated_at=NOW)

    old.upgrade()

    assert old.row("recording", shown).ever_finished is False
    assert old.row("recording", own).ever_finished is True
    assert old.row("recording", shown).ever_started is True


@pytest.mark.parametrize(("revision", "is_started"), [(FIRST, True), (SECOND, True), (FOURTH, False)])
def test_a_place_at_two_seconds_only_counts_where_it_did_already(
    open_at: Open, revision: str, is_started: bool
):
    """0003 counted it. Written after 0003, it is not a start."""
    old = open_at(revision)
    _, content_id = old.file(old.source(), "look.mp4")
    recording_id = old.recording(content_id)
    old.add("playback_position", content_id=content_id, position_ms=2000, finished=False, updated_at=NOW)

    old.upgrade()

    assert old.row("recording", recording_id).ever_started is is_started


@pytest.mark.parametrize("revision", [FIRST, SECOND])
def test_answers_get_their_time_from_their_own_event(open_at: Open, revision: str):
    old = open_at(revision)
    dated = {
        "origin": "suggested",
        "recorded_local": datetime(2024, 3, 14),
        "recorded_precision": "day",
        "recorded_origin": "owner",
    }
    twice, without_event = old.add("recording", **dated), old.add("recording", **dated)

    for days, target_id in ((5, twice), (3, twice), (1, uuid4())):
        old.event(
            "recording.date_set",
            target_type="recording",
            target_id=str(target_id),
            occurred_at=NOW - timedelta(days=days),
        )

    game_id = old.add("game", title="Hades", title_key="hades", origin="owner")
    renamed_at = NOW + timedelta(days=1)
    old.event("game.renamed", target_type="game", target_id=str(game_id), occurred_at=renamed_at)
    never_renamed = old.add("game", title="Celeste", title_key="celeste", origin="owner")

    old.upgrade()

    answers = [old.row("recording", item) for item in (twice, without_event)]
    assert [(row.date_answer, row.date_answered_at) for row in answers] == [
        ("chosen", NOW - timedelta(days=3)),
        ("chosen", None),
    ]
    assert [old.row("game", item).title_set_at for item in (game_id, never_renamed)] == [renamed_at, NOW]


def test_an_answer_without_a_date_of_the_owner_is_cleared(open_at: Open):
    old = open_at(FOURTH)
    answer = {"origin": "suggested", "date_answer": "chosen", "date_answered_at": NOW}
    left = old.add("recording", recorded_origin="file_name", **answer)
    right = old.add("recording", recorded_origin="owner", **answer)

    old.upgrade()

    assert old.row("recording", left).date_answer is None
    assert old.row("recording", left).date_answered_at is None
    assert old.row("recording", right).date_answered_at == NOW


@pytest.mark.parametrize("revision", [FIRST, SECOND, FOURTH])
def test_previews_stay_chosen_and_a_second_one_fits_beside_them(open_at: Open, revision: str):
    old = open_at(revision)
    source_id = old.source()
    _, content_id = old.file(source_id, "a.mkv")
    _, other_id = old.file(source_id, "b.mkv")
    made = add_preview(old, content_id, "succeeded")
    being_made_again = add_preview(old, other_id, "queued")
    thumbnail = add_preview(old, content_id, "succeeded", kind="thumbnail", detail=None)

    old.upgrade()

    rows = [old.row("derived_asset", item) for item in (made, being_made_again, thumbnail)]
    assert [(row.number, row.is_chosen) for row in rows] == [(1, True)] * 3
    assert [row.made_at for row in rows] == [NOW + timedelta(hours=1), None, None]
    assert rows[0].detail["audio_track"] == 1

    second = text(
        "INSERT INTO derived_asset"
        " (id, content_id, kind, config_key, number, is_chosen, state, store, created_at)"
        " VALUES (:id, :content_id, 'preview', 'h264-a1', 2, :is_chosen, 'pending', 'derived', now())"
    )

    with pytest.raises(IntegrityError, match="uq_derived_asset_chosen"), old.connection.begin_nested():
        old.connection.execute(second, {"id": uuid4(), "content_id": content_id, "is_chosen": True})

    old.connection.execute(second, {"id": uuid4(), "content_id": content_id, "is_chosen": False})


@pytest.mark.parametrize("revision", [FIRST, SECOND, FOURTH])
def test_bookmarks_on_a_file_and_a_page_stay_and_stay_unique(open_at: Open, revision: str):
    old = open_at(revision)
    entry_id, content_id = old.file(old.source(), "map.pdf")
    marked = {"entry_id": entry_id, "content_id": content_id}
    kept = [old.add("bookmark", **marked), old.add("bookmark", page_number=3, **marked)]

    old.upgrade()

    assert all(old.row("bookmark", item).left_behind_at is None for item in kept)
    again = text(
        "INSERT INTO bookmark (id, entry_id, content_id, page_number, funny, created_at, updated_at)"
        " VALUES (:id, :entry_id, :content_id, :page_number, false, now(), now())"
    )

    for page_number in (None, 3):
        with pytest.raises(IntegrityError), old.connection.begin_nested():
            old.connection.execute(again, {"id": uuid4(), "page_number": page_number, **marked})

    old.connection.execute(text("UPDATE bookmark SET left_behind_at = now()"))

    for page_number in (None, 3):
        old.connection.execute(again, {"id": uuid4(), "page_number": page_number, **marked})
