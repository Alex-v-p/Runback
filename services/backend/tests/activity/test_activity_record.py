from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, delete, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent
from runback.activity.safety import safe_text
from runback.activity.service import OWNER, ActivityDataTooLarge, Actor, SensitiveActivityData, record
from runback.core.correlation import correlation
from runback.core.db import session_scope


def rename_game(db: Session, **changed) -> ActivityEvent:
    values = {
        "actor": OWNER,
        "action": "game.renamed",
        "target_type": "game",
        "target_id": uuid4(),
        "summary": "Renamed Terraria",
        "source": "web",
        **changed,
    }

    return record(db, **values)


def test_an_event_keeps_what_was_recorded(db: Session):
    target = uuid4()
    event = rename_game(
        db, actor=Actor("ai", "titles"), target_id=target, changes={"game": target, "title": ["a", "b"]}
    )
    db.refresh(event)

    assert (event.actor_type, event.actor_label, event.outcome) == ("ai", "titles", "succeeded")
    assert event.target_id == str(target)
    assert event.changes == {"game": str(target), "title": ["a", "b"]}


def test_the_correlation_of_the_request_is_the_default(db: Session):
    request_id = uuid4()

    with correlation(request_id):
        assert rename_game(db).correlation_id == request_id


def test_a_repeated_idempotency_key_returns_the_first_event(db: Session):
    first = rename_game(db, idempotency_key="rename-1")
    second = rename_game(db, idempotency_key="rename-1", summary="Renamed again")

    assert second.id == first.id
    assert second.summary == "Renamed Terraria"
    assert db.scalar(select(func.count()).select_from(ActivityEvent)) == 1


@pytest.mark.parametrize("change", [update(ActivityEvent).values(summary="x"), delete(ActivityEvent)])
def test_events_cannot_be_changed_or_deleted(db: Session, change):
    rename_game(db)

    with pytest.raises(IntegrityError, match="append-only"):
        db.execute(change)


@pytest.mark.parametrize(
    "data",
    [
        {"password": "x"},
        {"client": {"sessionToken": "x"}},
        {"headers": [{"Set-Cookie": "x"}]},
        {"API-Key": "x"},
        {"raw_prompt": "x"},
    ],
)
@pytest.mark.parametrize("field", ["changes", "ai"])
def test_credentials_and_prompts_are_refused(field: str, data: dict):
    # Refused before the database is used, so no session is needed.
    with pytest.raises(SensitiveActivityData):
        rename_game(Session(), **{field: data})


def test_events_cannot_be_truncated_also_by_a_replica_session(db: Session):
    rename_game(db)
    db.execute(text("SET LOCAL session_replication_role = replica"))

    with pytest.raises(IntegrityError, match="append-only"):
        db.execute(text("TRUNCATE activity_event"))


def test_secrets_inside_values_are_removed(db: Session):
    event = rename_game(
        db,
        summary="Could not open smb://owner:hunter2@nas.example/share",
        changes={"error": ["Bearer abcdefghijklmnopqrstuvwxyz"]},
    )

    assert event.summary == "Could not open smb://[removed]@nas.example/share"
    assert event.changes == {"error": ["[removed]"]}


def test_large_details_are_refused_and_long_texts_are_cut():
    with pytest.raises(ActivityDataTooLarge):
        rename_game(Session(), changes={"body": "x" * 200_000})

    assert len(safe_text("x" * 2000, 1000)) == 1000


def test_a_part_of_a_part_is_filed_under_the_task_with_its_correlation(db: Session):
    task = rename_game(db, correlation_id=uuid4())
    part = rename_game(db, parent_event_id=task.id)
    deeper = rename_game(db, parent_event_id=part.id)

    assert deeper.parent_event_id == task.id
    assert part.correlation_id == deeper.correlation_id == task.correlation_id


def test_the_same_key_at_the_same_moment_gives_one_event(committed_database: Engine):
    def record_once() -> UUID:
        with session_scope() as session:
            return rename_game(session, idempotency_key="rename-1").id

    with ThreadPoolExecutor(max_workers=1) as other:
        with session_scope() as session:
            first = rename_game(session, idempotency_key="rename-1").id
            second = other.submit(record_once)

            # The other request waits for this transaction instead of adding its own event.
            with pytest.raises(TimeoutError):
                second.result(timeout=0.5)

        assert second.result(timeout=10) == first
