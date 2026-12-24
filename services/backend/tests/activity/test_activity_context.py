"""What an event keeps besides the change: names of then, where it was done, and what it answers."""

from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.activity.context import contexts_of, recording_names
from runback.activity.models import ActivityEvent
from runback.activity.service import (
    APP,
    OWNER,
    SensitiveActivityData,
    find_unanswered,
    record,
)
from runback.api.security import PAGE_HEADER
from runback.core.browser import Browser, acting_in
from tests.games.library import Library


def about(db: Session, target_type: str, target_id: UUID | None, **values) -> ActivityEvent:
    return record(
        db,
        **{
            "actor": OWNER,
            "action": "thing.changed",
            "target_type": target_type,
            "target_id": target_id,
            "summary": "Changed",
            "source": "web",
            **values,
        },
    )


@pytest.fixture
def library(db: Session) -> Library:
    return Library(db)


def test_an_event_about_a_file_keeps_the_names_of_then(library: Library, db: Session):
    video = library.file("2024/Terraria/Run A/Session 2.mp4")
    library.refresh()
    event = about(db, "entry", video.id)

    game = library.game("Terraria")
    game.title = "Another name"
    video.name = "Renamed.mp4"
    library.source("Recordings").display_name = "Old recordings"
    db.flush()
    db.refresh(event)

    context = event.context or {}
    assert context["file"] == {"id": str(video.id), "name": "Session 2.mp4"}
    assert context["folder"]["path"] == "2024/Terraria/Run A"
    assert context["year"]["name"] == "2024"
    assert context["source"]["name"] == "Recordings"
    assert context["game"] == {"id": str(game.id), "name": "Terraria"}
    assert context["playthrough"]["name"] == "Run A"
    assert context["recording"]["id"] == str(library.recording(video).id)


def test_an_event_is_found_by_a_game_of_then(library: Library, db: Session):
    video = library.file("2024/Terraria/Session 2.mp4")
    picture = library.file("2024/Terraria/map.png")
    library.refresh()
    events = {about(db, "entry", item.id).id for item in (video, picture)}
    game_id = str(library.game("Terraria").id)

    found = db.scalars(
        select(ActivityEvent.id).where(ActivityEvent.context.contains({"game": {"id": game_id}}))
    )
    assert set(found) == events


@pytest.mark.parametrize("target", [("account", None), ("check_up_question", "a:b"), ("entry", uuid4())])
def test_a_target_without_a_file_has_no_context(db: Session, target: tuple):
    assert about(db, *target).context is None


def test_only_what_the_owner_does_has_a_browser_by_itself(db: Session):
    session_id = uuid4()

    with acting_in(Browser("Firefox on Linux", session_id), in_check_up=True):
        by_owner = about(db, "account", None)
        by_app = about(db, "account", None, actor=APP)

    assert (by_owner.device_label, by_owner.auth_session_id) == ("Firefox on Linux", session_id)
    assert by_owner.marks == ["check-up"]
    assert (by_app.device_label, by_app.auth_session_id, by_app.marks) == (None, None, None)


@pytest.mark.parametrize("field", ["context", "facts"])
def test_the_new_fields_hold_no_secret(db: Session, field: str):
    with pytest.raises(SensitiveActivityData):
        about(db, "account", None, **{field: {"setup_token": "x"}})

    event = about(db, "account", None, **{field: {"name": "smb://owner:hunter2@nas.example/share"}})
    assert "hunter2" not in str(getattr(event, field))


def test_a_question_is_answered_once(db: Session):
    place = uuid4()
    question = about(db, "dataset", place, action="dataset.unavailable", outcome="pending")
    assert find_unanswered(db, "dataset", place, ["dataset.unavailable"]) is question
    assert find_unanswered(db, "dataset", uuid4(), ["dataset.unavailable"]) is None

    about(db, "dataset", place, action="dataset.available", answers_event_id=question.id)

    assert find_unanswered(db, "dataset", place, ["dataset.unavailable"]) is None


@pytest.mark.parametrize(("page", "marks"), [("check-up", ["check-up"]), ("player", None), (None, None)])
def test_a_request_names_its_browser_and_page(
    signed_in_client: TestClient, library: Library, db: Session, page: str | None, marks: list | None
):
    video = library.file("2024/Terraria/Session 2.mp4")
    library.refresh()
    db.commit()
    headers = {} if page is None else {PAGE_HEADER: page}

    answer = signed_in_client.put(
        f"/api/recordings/{library.recording(video).id}/title", json={"title": "Finale"}, headers=headers
    )
    event = db.get_one(ActivityEvent, UUID(answer.json()["event_id"]))

    assert event.device_label == "test browser"
    assert event.auth_session_id is not None
    assert event.marks == marks


def test_more_targets_than_one_query_can_hold(library: Library, db: Session):
    """PostgreSQL takes at most 65,535 parameters."""
    first, last = library.file("2024/Terraria/a.mp4"), library.file("2024/Terraria/b.mp4")
    library.refresh()
    unknown = [("entry", str(uuid4())) for _ in range(66_000)]

    contexts = contexts_of(db, [("entry", str(first.id)), *unknown, ("entry", str(last.id))])

    assert [context["file"]["name"] for context in contexts.values()] == ["a.mp4", "b.mp4"]

    recordings = [library.recording(item).id for item in (first, last)]
    names = recording_names(db, [recordings[0], *(uuid4() for _ in range(66_000)), recordings[1]])
    assert set(names) == set(recordings)
