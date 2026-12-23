from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from runback.activity import undo
from runback.activity.models import ActivityEvent
from runback.activity.service import OWNER, Actor, record


@pytest.fixture
def titles(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, dict]]:
    """A stand-in for another feature: items with fields, and undo registered for renaming them."""
    items: dict[str, dict] = {}
    monkeypatch.setattr(undo, "_handlers", {})

    undo.register(
        undo.UndoHandler(
            action="item.changed",
            current=lambda db, event: items.get(event.target_id),
            restore=lambda db, event, values: items[event.target_id].update(values),
        )
    )
    yield items


def change(db: Session, items: dict, item: str, parent: ActivityEvent | None = None, **values):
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
