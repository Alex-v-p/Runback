"""Upgrading filled databases to what is kept about checks, this installation and its last restore."""

from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from runback.sources.service import folder_marks
from tests.migrations.conftest import Open
from tests.migrations.test_migrations_design_records import NOW, OldDatabase

FIRST = "0001"
# The first ones with saved pictures and whole checks, and with joined files.
WITH_PICTURES = "0002_media_details"
WITH_JOINS = "0002_possible_moves"
SIXTH = "0006_activity_search"
HOUR = timedelta(hours=1)


def add_year(old: OldDatabase, source_id: UUID, name: str, **values: Any) -> UUID:
    return old.add(
        "dataset",
        **{
            "source_id": source_id,
            "relative_path": name,
            "display_name": name,
            "health": "healthy",
            "generation": 1,
            **values,
        },
    )


def add_run(old: OldDatabase, dataset_id: UUID, state: str, **values: Any) -> UUID:
    counts = dict.fromkeys(
        ("seen_directories", "seen_files", "added", "changed", "missing", "moved", "error_count"), 0
    )

    return old.add(
        "scan_run", dataset_id=dataset_id, generation=1, state=state, trigger="owner", **counts, **values
    )


def held(old: OldDatabase, entry_id: UUID, content_id: UUID, **values: Any) -> UUID:
    return old.add(
        "entry_content",
        **{
            "entry_id": entry_id,
            "content_id": content_id,
            "valid_from": NOW,
            "reason": "first_seen",
            **values,
        },
    )


def change(old: OldDatabase, table: str, row_id: UUID, **values: Any) -> None:
    changes = ", ".join(f"{name} = :{name}" for name in values)
    old.connection.execute(text(f"UPDATE {table} SET {changes} WHERE id = :id"), {"id": row_id, **values})


@pytest.mark.parametrize("revision", [FIRST, SIXTH])
def test_the_beginning_of_a_check_is_only_known_from_its_own_run(open_at: Open, revision: str):
    old = open_at(revision)
    source_id = old.source()
    known = add_year(old, source_id, "2024", last_complete_scan_at=NOW)
    forgotten = add_year(old, source_id, "2023", last_complete_scan_at=NOW - 5 * HOUR)
    never = add_year(old, source_id, "2022")

    add_run(old, known, "complete", started_at=NOW - 9 * HOUR, finished_at=NOW - 8 * HOUR)
    add_run(old, known, "complete", started_at=NOW - HOUR, finished_at=NOW)
    add_run(old, known, "incomplete", started_at=NOW + HOUR, finished_at=NOW + 2 * HOUR)
    # The run of its last complete check was cleaned up. The one that is left says nothing about it.
    add_run(old, forgotten, "incomplete", started_at=NOW - HOUR, finished_at=NOW)
    add_run(old, never, "failed", started_at=NOW - HOUR, finished_at=NOW)

    old.upgrade()

    years = [old.row("dataset", item) for item in (known, forgotten, never)]
    assert [year.last_complete_scan_started_at for year in years] == [NOW - HOUR, None, None]
    assert [year.last_complete_scan_at for year in years] == [NOW, NOW - 5 * HOUR, None]
    assert [year.last_complete_scan_restores for year in years] == [0, 0, 0]


@pytest.mark.parametrize("revision", [WITH_JOINS, SIXTH])
def test_what_checks_proved_is_kept_and_the_rest_stays_unknown(open_at: Open, revision: str):
    old = open_at(revision)
    source_id = old.source()
    _, other_bytes = old.file(source_id, "other bytes.mp4")

    there, there_content = old.file(source_id, "there.mp4")
    gone, gone_content = old.file(source_id, "gone.mp4")
    joined, joined_content = old.file(source_id, "joined.mp4")
    replaced, replaced_content = old.file(source_id, "replaced.mp4")
    returned, returned_content = old.file(source_id, "returned.mp4")
    written_over, written_over_content = old.file(source_id, "written over.mp4")

    change(old, "entry", gone, presence="missing", missing_since=NOW)
    change(old, "entry", joined, presence="missing", missing_since=NOW, joined_into_id=there)
    change(old, "entry", replaced, content_id=other_bytes)
    change(old, "entry", written_over, content_id=None, stability="growing")

    later = {"valid_from": NOW + HOUR, "reason": "replaced"}
    intervals = {
        "there": held(old, there, there_content),
        "gone": held(old, gone, gone_content),
        "joined": held(old, joined, joined_content),
        "replaced": held(old, replaced, replaced_content, valid_to=NOW + HOUR),
        "its successor": held(old, replaced, other_bytes, **later),
        "returned, at first": held(old, returned, returned_content, valid_to=NOW + HOUR),
        "returned, between": held(old, returned, other_bytes, valid_to=NOW + 2 * HOUR, **later),
        "returned, now": held(old, returned, returned_content, valid_from=NOW + 2 * HOUR, reason="replaced"),
        "written over": held(old, written_over, written_over_content, valid_to=NOW + HOUR),
    }

    old.upgrade()

    found = {name: old.row("entry_content", item).last_found for name, item in intervals.items()}
    assert {name: state for name, state in found.items() if state is not None} == {
        "gone": "gone",
        "replaced": "other_file",
        "returned, between": "other_file",
    }


@pytest.mark.parametrize("revision", [FIRST, SIXTH])
def test_a_file_that_was_gone_stays_gone_in_a_source_that_is_no_longer_used(open_at: Open, revision: str):
    old = open_at(revision)
    source_id = old.source(health="offline")
    entry_id, content_id = old.file(source_id, "gone.mp4")
    change(old, "entry", entry_id, presence="missing", missing_since=NOW)
    interval_id = held(old, entry_id, content_id)
    change(old, "source", source_id, removed_at=NOW + HOUR)

    old.upgrade()

    assert old.row("entry_content", interval_id).last_found == "gone"


@pytest.mark.parametrize("revision", [WITH_PICTURES, SIXTH])
def test_two_saved_pictures_of_one_moment_both_stay_and_only_one_holds_it(open_at: Open, revision: str):
    old = open_at(revision)
    _, content_id = old.file(old.source(), "a.mp4")

    def frame(at_ms: int, **values: Any) -> UUID:
        defaults = {"kept": True, "state": "ready", "frame_ms": 1000, "created_at": NOW}

        return old.add("saved_frame", content_id=content_id, at_ms=at_ms, **{**defaults, **values})

    second = frame(1010, created_at=NOW + HOUR)
    first = frame(1001)
    downloaded = frame(1002, kept=False)
    pending = frame(1003, state="pending", frame_ms=None)

    old.upgrade()

    holders = [old.row("saved_frame", item).holds_picture for item in (first, second, downloaded, pending)]
    assert holders == [True, False, True, False]

    # The job of today learns the moment at its end and knows nothing of holding it: it must not fail.
    change(old, "saved_frame", pending, state="ready", frame_ms=1000)

    with pytest.raises(IntegrityError, match="uq_saved_frame_picture"), old.connection.begin_nested():
        change(old, "saved_frame", pending, holds_picture=True)

    change(old, "saved_frame", first, deleted_at=NOW)
    change(old, "saved_frame", pending, holds_picture=True)


@pytest.mark.parametrize("revision", [WITH_PICTURES, SIXTH])
def test_nothing_is_made_up_about_old_files(open_at: Open, revision: str):
    old = open_at(revision)
    entry_id, content_id = old.file(old.source(), "a.mp4")
    old.add("media_probe", content_id=content_id, state="ok", full_checked_at=NOW)
    asset_id = old.add(
        "derived_asset",
        content_id=content_id,
        kind="thumbnail",
        config_key="480",
        state="ready",
        store="derived",
    )

    old.upgrade()

    assert old.connection.scalar(text("SELECT count(*) FROM installation")) == 0
    # A whole check is known to have ended, but not when it began or which file it read.
    assert old.connection.scalar(text("SELECT count(*) FROM damage_check")) == 0
    assert old.row("media_probe", content_id, "content_id").full_checked_at == NOW
    assert old.row("derived_asset", asset_id).made_from is None

    check = text(
        "INSERT INTO damage_check (entry_id, content_id, kind, started_at, finished_at, restores,"
        " found_damage) VALUES (:entry_id, :content_id, :kind, now(), now(), 0, false)"
    )

    for kind in ("ends", "whole"):
        old.connection.execute(check, {"entry_id": entry_id, "content_id": content_id, "kind": kind})


def test_there_is_one_installation(open_at: Open):
    old = open_at(SIXTH)
    old.upgrade()
    insert = text(
        "INSERT INTO installation (id, number, restores, created_at) VALUES (:id, :number, 0, now())"
    )
    old.connection.execute(insert, {"id": 1, "number": uuid4()})

    for row_id in (1, 2):
        with pytest.raises(IntegrityError), old.connection.begin_nested():
            old.connection.execute(insert, {"id": row_id, "number": uuid4()})


def test_marked_folders_are_found_without_reading_every_file(open_at: Open):
    old = open_at(SIXTH)
    source_id = old.source()
    old.file(source_id, "a.mp4")
    old.connection.execute(
        text(
            "INSERT INTO entry (id, source_id, dataset_id, kind, name, relative_path, name_key, sort_key,"
            " depth, presence, access, stability, first_seen_at, last_seen_at, last_seen_generation)"
            " SELECT gen_random_uuid(), source_id, dataset_id,"
            " CASE WHEN number % 10 = 0 THEN 'directory' ELSE 'file' END, number, number, number, number, 1,"
            " 'present', CASE WHEN number = 50 THEN 'denied' ELSE 'ok' END, 'stable', now(), now(), 1"
            " FROM entry, generate_series(1, 5000) AS number"
        )
    )
    old.upgrade()
    old.connection.execute(text("ANALYZE entry"))
    asked: list[tuple[str, Any]] = []

    @event.listens_for(old.connection, "before_cursor_execute")
    def remember(_connection: Any, _cursor: Any, statement: str, parameters: Any, *_rest: Any) -> None:
        asked.append((statement, parameters))

    with Session(old.connection) as db:
        assert folder_marks(db).denied == {(source_id, "50")}

    statement, parameters = asked[0]
    plan = old.connection.exec_driver_sql(f"EXPLAIN {statement}", parameters).scalars().all()
    assert any("ix_entry_marked_folder" in line for line in plan), plan


def test_going_back_is_refused_and_loses_nothing(open_at: Open):
    old = open_at(SIXTH)
    old.upgrade()
    old.connection.commit()

    with pytest.raises(NotImplementedError):
        command.downgrade(old.config, SIXTH)

    old.connection.rollback()
    revision = old.connection.scalar(text("SELECT version_num FROM alembic_version"))
    assert revision == "0007_checks_and_restores"
