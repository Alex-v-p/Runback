from collections.abc import Iterator, Sequence

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from runback.activity import undo
from runback.activity.models import ActivityEvent
from runback.activity.service import OWNER, Actor, record
from runback.core.errors import Conflict


@pytest.fixture
def titles(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str | None, dict]]:
    """A stand-in for another feature: items with fields, and undo registered for renaming them."""
    items: dict[str | None, dict] = {}
    monkeypatch.setattr(undo, "_handlers", {})

    def restore(db: Session, event: ActivityEvent, steps: Sequence[undo.UndoStep]) -> None:
        for step in steps:
            items[step.event.target_id].update(step.restored)

    undo.register(
        undo.UndoHandler(
            action="item.changed",
            current=lambda db, event, *, lock: items.get(event.target_id),
            restore=restore,
        )
    )
    yield items


def change(db: Session, items: dict, item: str | None, parent: ActivityEvent | None = None, **values):
    changes = {name: {"before": items[item][name], "after": value} for name, value in values.items()}
    items[item].update(values)

    return record(
        db,
        actor=OWNER,
        action="item.changed",
        target_type="item",
        target_id=item,
        summary=f"Changed {item}",
        changes=changes,
        source="web",
        parent_event_id=None if parent is None else parent.id,
    )


def count_events(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(ActivityEvent)) or 0


def test_undo_restores_and_records_one_entry(signed_in_client: TestClient, db: Session, titles: dict):
    titles["a"] = {"title": "Old", "note": ""}
    renamed = change(db, titles, "a", title="New")
    # Another field changed afterwards does not block.
    change(db, titles, "a", note="keep me")

    preview = signed_in_client.get(f"/api/activity/{renamed.id}").json()["undo"]
    first = signed_in_client.post(f"/api/activity/{renamed.id}/undo").json()
    second = signed_in_client.post(f"/api/activity/{renamed.id}/undo").json()

    assert preview["available"]
    assert preview["steps"][0]["changes"] == {"title": {"before": "New", "after": "Old"}}
    assert titles["a"] == {"title": "Old", "note": "keep me"}
    assert first["corrects_event_id"] == str(renamed.id)
    assert first["action"] == "item.changed.undone"
    assert second["id"] == first["id"]
    assert count_events(db) == 3

    after = signed_in_client.get(f"/api/activity/{renamed.id}").json()

    assert after["undo"]["reason"] == "already_undone"
    assert after["changes"] == {"title": {"before": "Old", "after": "New"}}


def test_the_older_of_two_changes_waits_for_the_newer(
    signed_in_client: TestClient, db: Session, titles: dict
):
    titles["a"] = {"title": "One"}
    older = change(db, titles, "a", title="Two")
    newer = change(db, titles, "a", title="Three")

    refused = signed_in_client.post(f"/api/activity/{older.id}/undo")

    assert (refused.status_code, refused.json()["code"]) == (409, "undo_changed_since")
    assert titles["a"]["title"] == "Three"

    assert signed_in_client.post(f"/api/activity/{newer.id}/undo").status_code == 200
    assert signed_in_client.post(f"/api/activity/{older.id}/undo").status_code == 200
    assert titles["a"]["title"] == "One"


def test_an_older_change_waits_also_when_the_value_fits_it_again(db: Session, titles: dict):
    titles["a"] = {"title": "A"}
    first = change(db, titles, "a", title="B")
    second = change(db, titles, "a", title="A")
    third = change(db, titles, "a", title="B")

    assert undo.plan(db, first, OWNER).reason == "changed_since"

    # Undone changes, and the entries that undid them, are not in the way.
    for event in (third, second, first):
        undo.undo(db, event.id, actor=OWNER, source="web")

    assert titles["a"]["title"] == "A"


def test_the_newer_change_can_be_a_part_and_the_target_can_have_no_id(db: Session, titles: dict):
    titles[None] = {"theme": "dark"}
    first = change(db, titles, None, theme="light")
    task = record(db, actor=OWNER, action="items.saved", target_type="item", summary="Saved", source="web")
    change(db, titles, None, parent=task, theme="dark")
    change(db, titles, None, parent=task, theme="light")

    assert undo.plan(db, first, OWNER).reason == "changed_since"

    undo.undo(db, task.id, actor=OWNER, source="web")

    assert undo.plan(db, first, OWNER).available


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("Server: ftp://me:pw@box/world", "Server moved"),
        ("Server moved", "Server: ftp://me:pw@box/world"),
    ],
)
def test_text_that_was_not_kept_exactly_is_never_restored(
    signed_in_client: TestClient, db: Session, titles: dict, old: str, new: str
):
    titles["a"] = {"note": old, "title": "Old"}
    edited = change(db, titles, "a", note=new, title="New")

    preview = signed_in_client.get(f"/api/activity/{edited.id}").json()
    refused = signed_in_client.post(f"/api/activity/{edited.id}/undo")

    assert preview["undo"]["reason"] == "not_kept"
    assert preview["changes"]["note"]["not_kept"] is True
    assert preview["changes"]["title"] == {"before": "Old", "after": "New"}
    assert refused.json()["code"] == "undo_not_kept"
    assert titles["a"] == {"note": new, "title": "New"}


@pytest.mark.parametrize("changes", [None, {"merged": 2}])
def test_a_part_that_cannot_be_reversed_blocks_the_whole_task(db: Session, titles: dict, changes):
    titles["a"] = {"title": "A"}
    task = record(db, actor=OWNER, action="items.saved", target_type="item", summary="Saved", source="web")
    renamed = change(db, titles, "a", parent=task, title="A2")
    record(
        db,
        actor=OWNER,
        action="item.changed",
        target_type="item",
        target_id="b",
        summary="Merged",
        changes=changes,
        source="web",
        parent_event_id=task.id,
    )

    assert undo.plan(db, task, OWNER).reason == "not_reversible"

    with pytest.raises(Conflict):
        undo.undo(db, task.id, actor=OWNER, source="web")

    assert titles["a"]["title"] == "A2"
    assert undo.plan(db, renamed, OWNER).available


def test_only_undo_locks_and_the_preview_shows_the_first_steps(
    signed_in_client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
):
    locks = []

    def current(db: Session, event: ActivityEvent, *, lock: bool) -> dict:
        locks.append(lock)
        return {"title": "New"}

    monkeypatch.setattr(undo, "_handlers", {})
    undo.register(undo.UndoHandler("item.changed", current, restore=lambda db, event, steps: None))
    items = {str(number): {"title": "Old"} for number in range(60)}
    task = record(db, actor=OWNER, action="items.saved", target_type="item", summary="Saved", source="web")

    for item in items:
        change(db, items, item, parent=task, title="New")

    preview = signed_in_client.get(f"/api/activity/{task.id}").json()["undo"]

    assert (len(preview["steps"]), preview["step_count"]) == (50, 60)
    assert set(locks) == {False}

    locks.clear()
    undo.undo(db, task.id, actor=OWNER, source="web")

    assert set(locks) == {True}


def test_a_task_is_undone_as_a_whole_or_not_at_all(db: Session, titles: dict):
    titles["a"] = {"title": "A"}
    titles["b"] = {"title": "B"}
    task = record(db, actor=OWNER, action="items.saved", target_type="item", summary="Saved", source="web")
    change(db, titles, "a", parent=task, title="A2")
    change(db, titles, "a", parent=task, title="A3")
    change(db, titles, "b", parent=task, title="B2")

    titles["b"]["title"] = "changed elsewhere"

    assert undo.plan(db, task, OWNER).reason == "changed_since"

    titles["b"]["title"] = "B2"
    compensation = undo.undo(db, task.id, actor=OWNER, source="web")

    assert [titles["a"]["title"], titles["b"]["title"]] == ["A", "B"]
    assert compensation.corrects_event_id == task.id
    parts = db.scalars(select(ActivityEvent).where(ActivityEvent.parent_event_id == compensation.id))
    assert len(list(parts)) == 3
    assert undo.plan(db, task, OWNER).reason == "already_undone"


def test_who_and_what_can_be_undone(db: Session, titles: dict):
    titles["a"] = {"title": "Old"}
    renamed = change(db, titles, "a", title="New")
    failed = record(
        db,
        actor=OWNER,
        action="item.changed",
        target_type="item",
        target_id="a",
        outcome="failed",
        summary="Failed",
        source="web",
    )
    unregistered = record(
        db, actor=OWNER, action="item.seen", target_type="item", summary="Seen", source="web"
    )

    assert undo.plan(db, renamed, Actor("ai", "titles")).reason == "not_allowed"
    assert undo.plan(db, failed, OWNER).reason == "not_successful"
    assert undo.plan(db, unregistered, OWNER).reason == "not_reversible"

    del titles["a"]

    assert undo.plan(db, renamed, OWNER).reason == "target_gone"


def test_parts_with_different_targets_can_change_the_same_field(db: Session, monkeypatch: pytest.MonkeyPatch):
    """`item:a.title` in the change of another item is the same field as `title` of item a."""
    items = {"a": "One"}
    monkeypatch.setattr(undo, "_handlers", {})

    def restore(db: Session, event: ActivityEvent, steps: Sequence[undo.UndoStep]) -> None:
        for step in steps:
            items["a"] = next(iter(step.restored.values()))

    undo.register(
        undo.UndoHandler(
            action="pair.accepted",
            current=lambda db, event, *, lock: dict.fromkeys(event.changes or {}, items["a"]),
            restore=restore,
        )
    )

    def rename(target_id: str, name: str, title: str, parent: ActivityEvent | None = None) -> ActivityEvent:
        changes = {name: {"before": items["a"], "after": title}}
        items["a"] = title

        return record(
            db,
            actor=OWNER,
            action="pair.accepted",
            target_type="item",
            target_id=target_id,
            summary="Renamed",
            changes=changes,
            source="web",
            parent_event_id=None if parent is None else parent.id,
        )

    task = record(db, actor=OWNER, action="pairs.saved", target_type="item", summary="Saved", source="web")
    first = rename("b", "item:a.title", "Two", task)
    rename("c", "item:a.title", "Three", task)

    assert undo.plan(db, first, OWNER).reason == "changed_since"

    undo.undo(db, task.id, actor=OWNER, source="web")
    assert items["a"] == "One"

    older = rename("b", "item:a.title", "Two")
    newer = [rename("a", "title", "One"), rename("a", "title", "Two")]

    # The value fits again, but the newer changes stand.
    assert undo.plan(db, older, OWNER).reason == "changed_since"

    for event in (*reversed(newer), older):
        undo.undo(db, event.id, actor=OWNER, source="web")

    assert items["a"] == "One"


def test_a_field_that_gives_way_keeps_what_changed_since(
    signed_in_client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
):
    """History says what was put back, and a part without effect is tried again with the whole task."""
    items: dict[str | None, dict] = {"a": {"title": "A", "shelf": 1}, "b": {"title": "B", "shelf": 1}}
    monkeypatch.setattr(undo, "_handlers", {})

    def restore(db: Session, event: ActivityEvent, steps: Sequence[undo.UndoStep]) -> undo.Restored:
        for step in steps:
            items[step.event.target_id].update(step.restored)

        return undo.Restored(list(steps), recordings_not_back=sum(not step.changes for step in steps))

    undo.register(
        undo.UndoHandler(
            action="item.changed",
            current=lambda db, event, *, lock: items.get(event.target_id),
            restore=restore,
            gives_way=lambda event, name: name == "shelf",
        )
    )
    task = record(db, actor=OWNER, action="items.saved", target_type="item", summary="Saved", source="web")
    change(db, items, "a", parent=task, title="A2", shelf=2)
    moved = change(db, items, "b", parent=task, shelf=2)
    later = [change(db, items, item, shelf=3) for item in ("a", "b")]

    part = signed_in_client.post(f"/api/activity/{moved.id}/undo").json()

    assert (part["recordings_not_back"], items["b"]["shelf"]) == (1, 3)

    undo.undo(db, later[1].id, actor=OWNER, source="web")
    whole = signed_in_client.post(f"/api/activity/{task.id}/undo").json()

    assert items == {"a": {"title": "A", "shelf": 3}, "b": {"title": "B", "shelf": 1}}
    assert whole["recordings_not_back"] == 0
    detail = signed_in_client.get(f"/api/activity/{whole['id']}").json()
    assert detail["recordings_not_back"] == 0
    assert {part["target_id"]: part["changes"] for part in detail["parts"]} == {
        "a": {"title": {"before": "A2", "after": "A"}},
        "b": {"shelf": {"before": 2, "after": 1}},
    }
