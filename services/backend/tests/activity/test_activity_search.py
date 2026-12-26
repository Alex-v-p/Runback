"""Finding lines: only words of the owner, the same answers both ways, and never by reading everything."""

from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event as listener
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from runback.activity import history
from runback.activity.functions import FUNCTIONS
from runback.activity.lines import present
from runback.activity.models import ActivityEvent
from runback.sources.models import ContentMatch, EntryContent
from tests.activity.test_activity_history import NOON, add_event, listed
from tests.library.builder import LibraryBuilder

HASH = "fab0fab0fab0fab0"


def search(client: TestClient, q: str, **params) -> list[dict]:
    response = client.get("/api/activity", params={"q": q, **params})
    assert response.status_code == 200, response.text

    items: list[dict] = response.json()["items"]

    return items


# ---------------------------------------------------------------- what is searched


@pytest.mark.parametrize(
    "q", ["tool_failed", "tool", "media.preview", "preview", "fab", "succeeded", "folder_x"]
)
def test_codes_and_paths_find_nothing(signed_in_client: TestClient, db: Session, q: str):
    facts = {"error_code": "tool_failed", "work": "media.preview", "work_key": HASH, "reason": "succeeded"}
    context = {
        "file": {"id": str(uuid4()), "name": "clip.mp4"},
        "folder": {"name": "Winter", "path": "folder_x/Winter"},
    }
    changes = {
        "path": {"before": "folder_x/a", "after": "folder_x/b"},
        "health": {"before": "x", "after": "tool"},
    }
    add_event(db, summary="Work", action="work.failed", facts=facts, context=context, changes=changes)

    assert search(signed_in_client, q) == []


@pytest.mark.parametrize(
    ("q", "found"),
    [
        ("pokemon", "“Built a Pokémon gym here”"),
        ("Winter", "In NAS / 2024 / Winter."),
        ("beatsaber", "With BeatSaber."),
        ("firefox", "On Firefox."),
        ("game", None),
    ],
)
def test_a_line_says_where_the_word_was_found(
    signed_in_client: TestClient, db: Session, q: str, found: str | None
):
    add_event(
        db,
        action="note.changed",
        target_type="note",
        target_label="clip.mp4",
        device_label="Firefox",
        summary="Changed a note on clip.mp4",
        changes={"body": {"before": None, "after": "Built a Pokémon gym here"}},
        context={
            "file": {"name": "clip.mp4"},
            "folder": {"name": "Winter", "path": "2024/Winter"},
            "source": {"name": "NAS"},
            "earlier_games": [{"id": "b", "name": "BeatSaber"}],
        },
    )

    assert [item["found"] for item in search(signed_in_client, q)] == ([found] if found else [])


def test_the_files_under_a_line_are_named_and_counted(signed_in_client: TestClient, db: Session):
    task = add_event(
        db, action="file.hidden", target_type="library", target_label=None, summary="Hid 3 files"
    )

    for name in ("Snow 1.mp4", "snow 2.mp4", "Lava.mp4"):
        add_event(db, action="file.hidden", target_label=name, parent_event_id=task.id, summary="Hid it")

    [line] = search(signed_in_client, "snow")

    assert (line["part_count"], len(line["matching_parts"])) == (3, 2)
    assert line["found"] == "With Snow 1.mp4 and 1 more that fit."


def test_a_short_word_is_the_start_of_a_word_and_punctuation_is_no_word(
    signed_in_client: TestClient, db: Session
):
    add_event(db, summary="one", target_label="Ratchet & Clank")

    assert len(search(signed_in_client, "cl")) == 1
    assert search(signed_in_client, "an") == []
    assert len(search(signed_in_client, "ratchet & clank")) == 1
    assert search(signed_in_client, "&") == []


# ---------------------------------------------------------------- both ways to filter


def _mixed_history(db: Session) -> str:
    game = str(uuid4())
    asked = add_event(db, summary="asked", action="media.preview_requested", outcome="pending")
    add_event(db, summary="r", action="work.failed", outcome="failed", answers_event_id=asked.id)
    again = add_event(db, summary="busy", action="media.preview_requested", outcome="pending")
    add_event(db, summary="r", action="work.failed", outcome="failed", answers_event_id=again.id)
    later = NOON + timedelta(minutes=1)
    add_event(
        db,
        summary="r",
        action="work.retried",
        outcome="pending",
        answers_event_id=again.id,
        occurred_at=later,
    )
    away = add_event(db, summary="away", action="source.unavailable", outcome="pending", actor_type="app")
    add_event(db, summary="back", action="source.available", answers_event_id=away.id, actor_type="app")
    add_event(db, summary="still away", action="source.unavailable", outcome="pending", actor_type="app")
    group = add_event(db, summary="partly", target_type="library", target_label=None)
    add_event(db, summary="p", outcome="failed", parent_event_id=group.id, context={"game": {"id": game}})
    undone = add_event(db, summary="undone", target_id=game)
    add_event(db, summary="undo", action="game.renamed.undone", corrects_event_id=undone.id)
    add_event(db, summary="no", outcome="rejected", marks=["check-up"], facts={"alias": "Snow"})

    return game


def test_a_filter_gives_the_same_lines_for_few_and_for_very_many(
    signed_in_client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
):
    game = _mixed_history(db)
    filters: list[dict] = [
        *(
            {"result": item}
            for item in ("done", "partly", "failed", "cancelled", "refused", "waiting", "undone")
        ),
        *({"kind": item} for item in ("games", "preparing", "sources", "check-up")),
        {"about": f"game:{game}"},
        {"actor": "app"},
        {"q": "snow"},
        {"result": ["failed", "waiting"], "kind": "preparing"},
    ]
    few = [signed_in_client.get("/api/activity", params=item).json() for item in filters]
    monkeypatch.setattr(history, "MAX_COUNTED", 0)
    many = [signed_in_client.get("/api/activity", params=item).json() for item in filters]

    assert [page["items"] for page in few] == [page["items"] for page in many]
    assert [page["total"] for page in few] == [len(page["items"]) for page in few]
    # None where nothing fits, which needs no counting.
    assert {page["total"] for page in many} == {None, 0}
    assert sorted(item["summary"] for item in few[2]["items"]) == ["asked", "partly"]
    assert sorted(item["summary"] for item in few[5]["items"]) == ["busy", "still away"]


def test_only_the_first_page_is_counted(signed_in_client: TestClient, db: Session):
    for _ in range(3):
        add_event(db)

    first = signed_in_client.get("/api/activity", params={"kind": "games", "limit": 2}).json()
    second = signed_in_client.get(
        "/api/activity", params={"kind": "games", "limit": 2, "cursor": first["next_cursor"]}
    ).json()

    assert (first["total"], second["total"], len(second["items"])) == (3, None, 1)


# ---------------------------------------------------------------- about one thing


def test_the_lines_about_each_kind_of_thing(signed_in_client: TestClient, db: Session):
    playthrough, rule, saved = (str(uuid4()) for _ in range(3))
    file = {"file": {"id": "f", "name": "a.mp4"}, "folder": {"name": "W", "path": "2024/W"}}
    nas = {"source": {"key": "nas", "name": "NAS"}}
    add_event(db, summary="put in", facts={"names": {f"playthrough:{playthrough}": "Run A"}})
    add_event(db, summary="its note", context={"playthrough": {"id": playthrough}})
    add_event(db, summary="rule", changes={f"game_rule:{rule}.active": {"before": False, "after": True}})
    add_event(db, summary="search", target_type="saved_search", target_id=saved)
    add_event(db, summary="year away", context={**nas, "year": {"name": "2024", "year": 2024}})
    add_event(db, summary="other", context={**nas, "year": {"name": "Other", "year": None}})
    add_event(db, summary="folder", context={**nas, "folder": {"name": "W", "path": "2024/W"}})
    add_event(db, summary="gone", action="file.missing", context={**nas, **file})
    add_event(db, summary="note in it", action="note.added", context={**nas, **file})

    def about(thing: str) -> list[str]:
        return sorted(listed(signed_in_client, about=thing))

    assert about(f"playthrough:{playthrough}") == ["its note", "put in"]
    assert about(f"rule:{rule}") == ["rule"]
    assert about(f"search:{saved}") == ["search"]
    assert about("source:nas") == ["folder", "gone", "note in it", "other", "year away"]
    assert about("year:nas/2024") == ["year away"]
    assert about("year:nas/other") == ["other"]
    assert about("folder:nas/2024/W") == ["folder", "gone"]


def test_a_file_has_the_decisions_that_only_name_it_in_their_facts(signed_in_client: TestClient, db: Session):
    build = LibraryBuilder(db)
    source = build.source("Clips")
    original, other = build.video(source, "a.mp4"), build.video(source, "b.mp4")
    match = ContentMatch(
        reason="possible_move",
        state="accepted",
        entry_id=original.id,
        other_entry_id=other.id,
        content_id=original.content_id,
        other_content_id=other.content_id,
    )
    db.add(match)
    db.flush()

    if not db.scalars(select(EntryContent).where(EntryContent.entry_id == original.id)).first():
        db.add(EntryContent(entry_id=original.id, content_id=original.content_id, first_seen_at=NOON))
        db.flush()

    add_event(
        db, summary="moves", action="match.accepted", target_id=None, changes={"match_ids": [str(match.id)]}
    )
    add_event(
        db,
        summary="pair",
        action="copy.rejected",
        outcome="rejected",
        facts={"original": {"content_id": str(original.content_id), "name": "a.mp4"}},
    )

    assert sorted(listed(signed_in_client, about=f"file:{original.id}")) == ["moves", "pair"]


# ---------------------------------------------------------------- the new files of a check


def test_the_new_files_of_a_check_lead_to_the_file_of_now(signed_in_client: TestClient, db: Session):
    check = add_event(db, summary="check", action="scan.finished")
    build = LibraryBuilder(db)
    source = build.source("Clips")
    known, found, gone = (build.video(source, name) for name in ("known.mp4", "found.mp4", "gone.mp4"))

    for entry in (found, gone):
        entry.first_seen_event_id = check.id

    found.joined_into_id = known.id
    gone.presence = "missing"
    db.flush()

    files = signed_in_client.get(f"/api/activity/{check.id}/new-files").json()["items"]
    detail = signed_in_client.get(f"/api/activity/{check.id}").json()

    assert sorted((item["name"], item["id"], item["is_there"]) for item in files) == [
        ("found.mp4", str(known.id), True),
        ("gone.mp4", str(gone.id), False),
    ]
    assert detail["new_file_count"] == 2


# ---------------------------------------------------------------- speed


def _sequential_reads(plan: dict) -> bool:
    own = plan.get("Node Type") == "Seq Scan" and plan.get("Relation Name") == "activity_event"

    return own or any(_sequential_reads(child) for child in plan.get("Plans", []))


@pytest.mark.parametrize(
    "filters",
    [
        {"search": "snow"},
        {"search": "sn"},
        {"search": "abcd-1234"},
        {"kinds": ["games"]},
        {"kinds": ["check-up", "hidden"]},
        {"actors": ["connector"]},
        {"actions": ["game"]},
        *({"results": [item]} for item in ("partly", "failed", "cancelled", "refused", "waiting", "undone")),
        *(
            {"about": item}
            for item in (
                f"game:{UUID(int=1)}",
                f"file:{UUID(int=1)}",
                f"playthrough:{UUID(int=1)}",
                f"rule:{UUID(int=1)}",
                "source:nas",
                "year:nas/2024",
                "folder:nas/a",
            )
        ),
    ],
    ids=str,
)
def test_every_filter_has_an_index(db: Session, filters: dict):
    """With few rows PostgreSQL reads them all, so that is made unattractive here."""
    conditions = history._conditions(history.Filters(**filters), ZoneInfo("UTC"))
    query = select(ActivityEvent.id).where(*history._found_by_index(conditions))
    connection = db.connection()
    db.execute(text("SET LOCAL enable_seqscan = off"))

    def explain(_connection, _cursor, statement, parameters, _context, _many):
        return f"EXPLAIN (FORMAT JSON) {statement}", parameters

    listener.listen(connection, "before_cursor_execute", explain, retval=True)
    plan: Any = next(iter(connection.execute(query).one()))
    listener.remove(connection, "before_cursor_execute", explain)

    assert not _sequential_reads(plan[0]["Plan"])


def test_a_page_asks_no_more_for_more_lines_and_parts(db: Session):
    def tasks(number: int, parts: int) -> list[ActivityEvent]:
        made = []

        for _ in range(number):
            task = add_event(db, action="game.corrected", target_type="game", target_label="Mario")
            made.append(task)

            for _ in range(parts):
                add_event(
                    db,
                    action="game.corrected",
                    target_type="recording",
                    target_id=str(uuid4()),
                    parent_event_id=task.id,
                    facts={"scope": "recording"},
                    changes={"title": {"before": "a", "after": "b"}},
                )

        return made

    def queries(events: list[ActivityEvent]) -> int:
        seen = []
        connection = db.connection()

        def count(*_args) -> None:
            seen.append(1)

        listener.listen(connection, "before_cursor_execute", count)
        present(db, events, words=["snow"])
        listener.remove(connection, "before_cursor_execute", count)

        return len(seen)

    few, many = tasks(1, 2), tasks(5, 30)

    assert queries(few) == queries(many)


def test_the_functions_of_the_migration_are_those_of_the_models(db: Session):
    bodies = "SELECT proname, prosrc FROM pg_proc WHERE proname LIKE 'activity\\_%' ORDER BY proname"
    migrated = db.execute(text(bodies)).all()

    for function in FUNCTIONS:
        db.connection().connection.cursor().execute(function)

    assert db.execute(text(bodies)).all() == migrated
    assert len(migrated) == len(FUNCTIONS)
