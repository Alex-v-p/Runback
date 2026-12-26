from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent

NOON = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)


def add_event(db: Session, **changed) -> ActivityEvent:
    """Inserted directly, so a test can choose the time."""
    values = {
        "occurred_at": NOON,
        "actor_type": "owner",
        "action": "game.renamed",
        "target_type": "game",
        "target_id": "g1",
        "target_label": "Terraria",
        "outcome": "succeeded",
        "summary": "Renamed a game",
        "source": "web",
        **changed,
    }
    event = ActivityEvent(**values)
    db.add(event)
    db.flush()

    return event


def listed(client: TestClient, **params) -> list[str]:
    response = client.get("/api/activity", params=params)
    assert response.status_code == 200, response.text

    return [item["summary"] for item in response.json()["items"]]


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"target_type": "game", "target_id": "g1"}, ["rename"]),
        ({"action": "source"}, ["scan"]),
        ({"action": "game.renamed"}, ["rename"]),
        ({"actor": "app"}, ["scan"]),
        ({"outcome": ["failed", "cancelled"]}, ["scan"]),
        ({"q": "terrar"}, ["rename"]),
        ({"q": "100%"}, []),
        ({"actor": "app", "outcome": "succeeded"}, []),
        ({}, ["scan", "rename"]),
    ],
)
def test_filters_and_search(signed_in_client: TestClient, db: Session, params: dict, expected: list):
    add_event(db, summary="rename", target_label="Térraria")
    add_event(
        db,
        occurred_at=NOON + timedelta(hours=1),
        summary="scan",
        actor_type="app",
        action="source.scanned",
        target_type="source",
        target_id="s1",
        target_label="Videos",
        outcome="failed",
    )

    assert listed(signed_in_client, **params) == expected


def test_days_are_the_owners_days(signed_in_client: TestClient, db: Session):
    add_event(db, summary="new year", occurred_at=datetime(2026, 12, 31, 23, 30, tzinfo=UTC))
    add_event(db, summary="summer", occurred_at=datetime(2026, 7, 1, 22, 30, tzinfo=UTC))

    assert listed(signed_in_client, from_date="2027-01-01", to_date="2027-01-01") == ["new year"]
    assert listed(signed_in_client, from_date="2026-07-02", to_date="2026-07-02") == ["summer"]


@pytest.mark.parametrize("sort", ["newest", "oldest"])
def test_pages_neither_repeat_nor_skip(signed_in_client: TestClient, db: Session, sort: str):
    # All at the same moment: only the id keeps their order.
    expected = {str(add_event(db).id) for _ in range(7)}
    seen = []
    cursor = None

    while True:
        params = {"limit": 3, "sort": sort, **({"cursor": cursor} if cursor else {})}
        page = signed_in_client.get("/api/activity", params=params).json()
        seen += [item["id"] for item in page["items"]]
        cursor = page["next_cursor"]

        if cursor is None:
            break

        # Something new arrives between two pages.
        if sort == "newest":
            add_event(db, occurred_at=NOON + timedelta(days=1))

    assert len(seen) == len(set(seen))
    assert set(seen) == expected


def test_a_cursor_that_does_not_fit_is_refused(signed_in_client: TestClient, db: Session):
    add_event(db)
    add_event(db)
    cursor = signed_in_client.get("/api/activity", params={"limit": 1}).json()["next_cursor"]

    for params in ({"cursor": "nonsense"}, {"cursor": cursor, "sort": "oldest"}):
        response = signed_in_client.get("/api/activity", params=params)

        assert response.json()["code"] == "invalid_cursor"


def test_a_task_is_found_by_its_parts(signed_in_client: TestClient, db: Session):
    task = add_event(db, summary="bulk", target_type="playthrough", target_id="p1")
    add_event(db, summary="moved one", target_type="recording", target_id="r1", parent_event_id=task.id)
    add_event(db, summary="moved two", target_type="recording", target_id="r2", parent_event_id=task.id)

    everything = signed_in_client.get("/api/activity").json()["items"]
    of_recording = signed_in_client.get("/api/activity", params={"target_id": "r2"}).json()["items"]

    assert [(item["summary"], item["part_count"], item["matching_parts"]) for item in everything] == [
        ("bulk", 2, [])
    ]
    assert [part["summary"] for part in of_recording[0]["matching_parts"]] == ["moved two"]
    assert sorted(listed(signed_in_client, parent_id=str(task.id))) == ["moved one", "moved two"]


def test_a_correction_and_its_original_point_to_each_other(signed_in_client: TestClient, db: Session):
    original = add_event(db)
    correction = add_event(db, corrects_event_id=original.id)

    detail = signed_in_client.get(f"/api/activity/{original.id}").json()
    of_correction = signed_in_client.get(f"/api/activity/{correction.id}").json()

    assert detail["corrected_by_ids"] == [str(correction.id)]
    assert [item["id"] for item in detail["corrections"]] == [str(correction.id)]
    assert of_correction["original"]["id"] == str(original.id)


def test_an_unknown_entry_is_not_found(signed_in_client: TestClient):
    assert signed_in_client.get(f"/api/activity/{uuid4()}").status_code == 404


def test_every_search_word_must_fit_and_the_reference_finds_its_lines(
    signed_in_client: TestClient, db: Session
):
    number = uuid4()
    add_event(db, summary="first", target_label="Snow base", correlation_id=number)
    add_event(db, summary="second", target_label="Snow cave")
    reference = f"{number.hex[-8:-4]}-{number.hex[-4:]}"

    assert listed(signed_in_client, q="base snow") == ["first"]
    assert listed(signed_in_client, q=reference) == ["first"]


def test_lines_are_filtered_by_kind_and_result(signed_in_client: TestClient, db: Session):
    question = add_event(db, summary="question", action="scan.needs_confirmation", outcome="pending")
    add_event(db, summary="answered game", marks=["check-up"], outcome="rejected")
    add_event(db, summary="open question", action="scan.needs_confirmation", outcome="pending")
    add_event(db, summary="return", action="dataset.available", answers_event_id=question.id)

    assert listed(signed_in_client, kind="check-up") == ["answered game"]
    assert listed(signed_in_client, kind="games") == ["answered game"]
    assert listed(signed_in_client, result="refused") == ["answered game"]
    assert listed(signed_in_client, result="waiting") == ["open question"]
    assert sorted(listed(signed_in_client, kind="sources", result="done")) == ["question", "return"]


def test_asked_work_keeps_one_line_that_shows_how_it_ended(signed_in_client: TestClient, db: Session):
    asked = add_event(db, summary="asked", action="media.preview_requested", outcome="pending")
    add_event(db, summary="result", action="work.failed", outcome="failed", answers_event_id=asked.id)

    items = signed_in_client.get("/api/activity", params={"result": "failed"}).json()["items"]

    assert [(item["id"], item["outcome"]) for item in items] == [(str(asked.id), "failed")]

    add_event(
        db,
        occurred_at=NOON + timedelta(minutes=1),
        summary="again",
        action="work.retried",
        outcome="pending",
        answers_event_id=asked.id,
    )

    assert listed(signed_in_client, result="failed") == []
    assert listed(signed_in_client, result="waiting") == ["asked"]


def test_lines_of_actions_that_are_not_written_any_more_stay_out(signed_in_client: TestClient, db: Session):
    add_event(db, summary="old", action="job.retry")
    add_event(db, summary="kept")

    assert listed(signed_in_client) == ["kept"]


def test_the_lines_about_a_game_are_those_of_then_and_of_now(signed_in_client: TestClient, db: Session):
    game = str(uuid4())
    add_event(db, summary="then", target_id=None, context={"earlier_games": [{"id": game, "name": "A"}]})
    add_event(db, summary="itself", target_id=game)
    add_event(db, summary="other", target_id=str(uuid4()))

    assert sorted(listed(signed_in_client, about=f"game:{game}")) == ["itself", "then"]
    assert signed_in_client.get("/api/activity", params={"about": "game:x"}).status_code == 400


def test_a_link_opens_the_list_at_its_day_with_the_newer_lines_above(
    signed_in_client: TestClient, db: Session
):
    add_event(db, summary="before", occurred_at=NOON - timedelta(days=1))
    linked = add_event(db, summary="linked")
    add_event(db, summary="after", occurred_at=NOON + timedelta(days=1))

    page = signed_in_client.get("/api/activity", params={"around": str(linked.id)}).json()
    newer = {"cursor": page["newer_cursor"], "sort": "oldest"}

    assert [item["summary"] for item in page["items"]] == ["linked", "before"]
    assert listed(signed_in_client, **newer) == ["after"]
    assert signed_in_client.get("/api/activity/new", params={"since": str(linked.id)}).json() == {"count": 1}


def test_a_pair_is_found_by_the_file_that_only_its_facts_name(signed_in_client: TestClient, db: Session):
    facts = {"original": {"name": "lake evening.mkv"}, "copy": {"name": "small.mp4"}}
    add_event(db, summary="pair", action="copy.accepted", target_label="small.mp4", facts=facts)
    add_event(db, summary="other")

    assert listed(signed_in_client, q="evening") == ["pair"]
