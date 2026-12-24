from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, delete, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent
from runback.activity.safety import safe_text
from runback.activity.service import OWNER, ActivityDataTooLarge, Actor, SensitiveActivityData, record
from runback.api.security import CSRF_COOKIE, SESSION_COOKIE
from runback.auth.routes import DEVICE_COOKIE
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
        # Without CASCADE the tables that refer to it already refuse.
        db.execute(text("TRUNCATE activity_event CASCADE"))


def test_secrets_inside_values_are_removed(db: Session):
    event = rename_game(
        db,
        summary="Could not open smb://owner:hunter2@nas.example/share",
        changes={"error": ["Bearer abcdefghijklmnopqrstuvwxyz"]},
    )

    assert event.summary == "Could not open smb://[removed]@nas.example/share"
    assert event.changes == {"error": ["[removed]"]}


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        ("Cookie: runback_session=abcdef; theme=dark\nnext line", "Cookie: [removed]\nnext line"),
        ("set-cookie: a=b", "set-cookie: [removed]"),
        ("Authorization: Basic dXNlcjpwYXNz", "Authorization: [removed]"),
        ("sent bearer abcdefghijklmnopqrst twice", "sent [removed] twice"),
        ("host=db user=runback password=hunter2 port=5", "host=db user=runback password=[removed] port=5"),
        ("RUNBACK_SETUP_TOKEN='a b' x", "RUNBACK_SETUP_TOKEN=[removed] x"),
        ('{"api_key": "a\\"b", "page": 1}', '{"api_key": [removed], "page": 1}'),
        ("PWD: hunter2", "PWD: [removed]"),
        ("postgresql://u:p/w@db/x", "postgresql://[removed]@db/x"),
        ("postgresql://u:p@w@db/x", "postgresql://[removed]@db/x"),
        (
            "a -----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY----- b",
            "a [removed] b",
        ),
        # JSON inside a text, also when it was packed twice or cut off.
        (r"{\"password\": \"a \\\"b c\", \"page\": 1}", r"{\"password\": [removed], \"page\": 1}"),
        (r"{\\\"token\\\": \\\"a b\\\"}", r"{\\\"token\\\": [removed]}"),
        ('{"password": "a b', '{"password": [removed]'),
        (r"{\"password\": \"a b", r"{\"password\": [removed]"),
        (r"{\"Cookie\": \"a=b\"}", r"{\"Cookie\": [removed]"),
        # Headers as Python prints them.
        ("('cookie', 'session=abcdef')", "('cookie', [removed]"),
        ("[(b'authorization', b'Basic abc')]", "[(b'authorization', [removed]"),
        ("[('x-api-key', 'a b'), ('page', '1')]", "[('x-api-key', [removed]), ('page', '1')]"),
        ("{'secret': b'a b'}", "{'secret': [removed]}"),
        ("api key: abc", "api key: [removed]"),
        *(
            (f"{name}=abcdefghijk", f"{name}=[removed]")
            for name in (SESSION_COOKIE, CSRF_COOKIE, DEVICE_COOKIE)
        ),
        # Innocent, but it cannot be told apart from a secret.
        ("Secret: behind the waterfall", "Secret: [removed] the waterfall"),
        (
            "The secret door, a token of thanks, cookies and milk",
            "The secret door, a token of thanks, cookies and milk",
        ),
        ("See http://localhost:5210/watch at 12:30", "See http://localhost:5210/watch at 12:30"),
    ],
)
def test_forms_of_secrets(text: str, kept: str):
    assert safe_text(text, 1000) == kept
    # Cleaning twice changes nothing, so text that was cleaned before does not count as altered.
    assert safe_text(kept, 1000) == kept


def test_labels_are_cleaned_and_ids_with_a_secret_are_refused(db: Session):
    event = rename_game(db, actor=Actor("connector", "token=abc"), source="password=abc")

    assert (event.actor_label, event.source) == ("token=[removed]", "password=[removed]")

    for field in ("action", "target_id", "idempotency_key"):
        with pytest.raises(SensitiveActivityData):
            rename_game(Session(), **{field: "ftp://me:pw@box"})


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
