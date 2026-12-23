from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent
from runback.activity.service import OWNER, Actor, SensitiveActivityData, record
from runback.core.correlation import correlation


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
