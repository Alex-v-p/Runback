import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent
from runback.auth import limits
from runback.auth.models import Owner
from runback.auth.service import MIN_SETUP_TOKEN_LENGTH, PLACEHOLDER_SETUP_TOKEN, setup_code_state
from runback.core.config import get_settings
from runback.core.db import session_scope
from tests.auth.conftest import PASSWORD, SETUP_TOKEN


def set_up(client: TestClient, *, token: str = SETUP_TOKEN, password: str = PASSWORD):
    return client.post("/api/auth/setup", json={"setup_token": token, "password": password})


def test_setup_creates_the_owner_once_and_signs_them_in(client: TestClient, db: Session):
    assert client.get("/api/auth/status").json()["setup_required"]

    assert set_up(client).status_code == 204

    assert client.get("/api/app-info").status_code == 200
    assert not client.get("/api/auth/status").json()["setup_required"]
    assert set_up(client, password="another long password").json()["code"] == "already_set_up"
    assert db.scalars(select(Owner.password_hash)).one().startswith("$argon2id$")


@pytest.mark.parametrize("token", ["", "wrong-token", PLACEHOLDER_SETUP_TOKEN])
def test_setup_needs_the_setup_token(client: TestClient, db: Session, token: str):
    assert set_up(client, token=token).json()["code"] == "wrong_setup_token"
    assert db.scalar(select(func.count()).select_from(Owner)) == 0


@pytest.mark.parametrize(
    ("mode", "token", "state"),
    [
        ("demo", "", "missing"),
        ("demo", PLACEHOLDER_SETUP_TOKEN, "usable"),
        ("real", "", "missing"),
        ("demo", "short", "usable"),
        ("real", " " * MIN_SETUP_TOKEN_LENGTH, "missing"),
        ("real", PLACEHOLDER_SETUP_TOKEN, "example"),
        ("real", f" {PLACEHOLDER_SETUP_TOKEN} ", "example"),
        ("real", "x" * (MIN_SETUP_TOKEN_LENGTH - 1), "too_short"),
        ("real", "x" * MIN_SETUP_TOKEN_LENGTH, "usable"),
        ("real", SETUP_TOKEN, "usable"),
    ],
)
def test_which_configured_tokens_open_setup(
    monkeypatch: pytest.MonkeyPatch, mode: str, token: str, state: str
):
    monkeypatch.setenv("RUNBACK_MODE", mode)
    monkeypatch.setenv("RUNBACK_SETUP_TOKEN", token)
    get_settings.cache_clear()

    assert setup_code_state() == state


def test_a_real_library_refuses_setup_with_the_example_token(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("RUNBACK_MODE", "real")
    monkeypatch.setenv("RUNBACK_SETUP_TOKEN", PLACEHOLDER_SETUP_TOKEN)
    get_settings.cache_clear()

    assert client.get("/api/auth/status").json()["setup_code"] == "example"
    assert set_up(client, token=PLACEHOLDER_SETUP_TOKEN).json()["code"] == "setup_unavailable"
    assert db.scalar(select(func.count()).select_from(Owner)) == 0


def test_guessing_the_setup_token_does_not_keep_the_owner_out(client: TestClient, db: Session):
    for _attempt in range(limits.CLIENT_LIMIT):
        assert set_up(client, token="wrong-token").status_code == 403

    blocked = set_up(client, token="wrong-token")

    assert blocked.status_code == 429
    # Waiting would not help, so the answer must not ask for it.
    assert "minute" not in blocked.json()["detail"]
    assert set_up(client).status_code == 204


def test_each_kind_of_guessing_has_its_own_entry_in_the_history(client: TestClient, db: Session):
    for _attempt in range(limits.CLIENT_LIMIT + 2):
        set_up(client, token="wrong-token")

    assert set_up(client).status_code == 204

    for _attempt in range(limits.CLIENT_LIMIT + 2):
        client.post(
            "/api/auth/reset-password", json={"code": "AAAA-AAAA-AAAA-AAAA", "new_password": "x" * 12}
        )

    summaries = db.scalars(
        select(ActivityEvent.summary).where(ActivityEvent.action == "auth.attempts_blocked")
    ).all()

    assert sorted(summaries) == [
        "Many wrong reset codes were refused.",
        "Many wrong setup tokens were refused.",
    ]


def test_the_password_needs_twelve_characters(client: TestClient, db: Session):
    assert set_up(client, password="x" * 11).json()["code"] == "password_too_short"
    assert set_up(client, password="x" * 12).status_code == 204


@pytest.mark.parametrize("password", ["x" * 10_000, "\ud800" * 12, "wachtwoord-ëè-密码密码"])
def test_unusual_passwords_are_handled_without_an_error(client: TestClient, db: Session, password: str):
    response = client.post(
        "/api/auth/sign-in",
        # Escaped by hand: half a character cannot be sent as UTF-8.
        content=json.dumps({"password": password}).encode("ascii"),
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code in (401, 422)
    assert password not in response.text


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/auth/setup", {"setup_token": "\ud800", "password": PASSWORD}),
        ("/api/auth/reset-password", {"code": "\ud800", "new_password": PASSWORD}),
    ],
)
def test_half_a_character_in_a_secret_is_not_a_server_error(
    client: TestClient, db: Session, path: str, body: dict[str, str]
):
    response = client.post(
        path, content=json.dumps(body).encode("ascii"), headers={"Content-Type": "application/json"}
    )

    assert response.status_code in (400, 403, 422)


def test_two_setups_at_once_make_one_owner(committed_database: Engine, client: TestClient):
    with ThreadPoolExecutor(2) as pool:
        codes = sorted(response.status_code for response in pool.map(set_up, [client, client]))

    with session_scope() as db:
        assert db.scalar(select(func.count()).select_from(Owner)) == 1

    assert codes == [204, 409]


def test_setup_is_recorded_without_secrets(client: TestClient, db: Session):
    set_up(client, token="wrong-token")
    set_up(client)

    events = db.scalars(select(ActivityEvent).order_by(ActivityEvent.id)).all()
    written = " ".join(
        f"{event.summary} {event.changes} {event.facts} {event.context} {event.device_label}"
        for event in events
    )

    assert [(event.action, event.outcome) for event in events] == [
        ("auth.setup", "failed"),
        ("auth.setup", "succeeded"),
    ]
    assert PASSWORD not in written and SETUP_TOKEN not in written and "wrong-token" not in written
