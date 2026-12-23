from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent
from runback.auth import limits, service
from runback.auth.reset_code import print_reset_code
from runback.core.db import session_scope
from tests.auth.conftest import PASSWORD, SETUP_TOKEN, Clock

SignIn = Callable[..., TestClient]

NEW_PASSWORD = "a different passphrase"


def new_code() -> str:
    with session_scope() as db:
        return service.create_reset_code(db)


def reset(client: TestClient, code: str, password: str = NEW_PASSWORD):
    return client.post("/api/auth/reset-password", json={"code": code, "new_password": password})


def change(browser: TestClient, current: str, new: str = NEW_PASSWORD):
    return browser.post("/api/auth/password", json={"current_password": current, "new_password": new})


def test_a_changed_password_ends_every_session(client: TestClient, owner: None, sign_in: SignIn):
    here = sign_in()
    there = sign_in()

    assert change(here, PASSWORD).status_code == 204

    assert here.get("/api/app-info").status_code == 401
    assert there.get("/api/app-info").status_code == 401
    assert client.post("/api/auth/sign-in", json={"password": PASSWORD}).status_code == 401
    sign_in(NEW_PASSWORD)


def test_a_change_needs_the_current_password(client: TestClient, owner: None, sign_in: SignIn):
    browser = sign_in()

    assert change(browser, "not the password").json()["code"] == "wrong_password"
    assert change(browser, PASSWORD, "too short").json()["code"] == "password_too_short"
    assert browser.get("/api/app-info").status_code == 200
    sign_in()


def test_wrong_current_passwords_are_limited(committed_database: Engine, client: TestClient):
    client.post("/api/auth/setup", json={"setup_token": SETUP_TOKEN, "password": PASSWORD})
    client.headers["X-CSRF-Token"] = client.cookies["runback_csrf"]

    for _attempt in range(limits.CLIENT_LIMIT):
        assert change(client, "not the password").status_code == 400

    assert change(client, PASSWORD).status_code == 429


def test_a_reset_code_works_once_and_ends_every_session(client: TestClient, owner: None, sign_in: SignIn):
    browser = sign_in()
    code = new_code()

    assert reset(client, code.lower()).status_code == 204

    assert browser.get("/api/app-info").status_code == 401
    assert reset(client, code, "yet another passphrase").json()["code"] == "wrong_reset_code"
    sign_in(NEW_PASSWORD)


def test_a_reset_code_ends_after_fifteen_minutes(client: TestClient, owner: None, time: Clock):
    code = new_code()
    time.advance(minutes=15)

    assert reset(client, code).json()["code"] == "wrong_reset_code"


def test_a_password_that_is_too_short_keeps_the_code(client: TestClient, owner: None):
    code = new_code()

    assert reset(client, code, "x" * 11).json()["code"] == "password_too_short"
    assert reset(client, code).status_code == 204


def test_only_the_newest_code_works_and_a_password_change_voids_it(
    client: TestClient, owner: None, sign_in: SignIn
):
    first = new_code()
    second = new_code()
    assert reset(client, first).status_code == 400

    change(sign_in(), PASSWORD)

    assert reset(client, second).status_code == 400


def test_wrong_codes_are_limited_and_a_new_code_lifts_the_block(client: TestClient, owner: None):
    for _attempt in range(limits.CLIENT_LIMIT):
        assert reset(client, "AAAA-AAAA-AAAA-AAAA").status_code == 400

    blocked = reset(client, "AAAA-AAAA-AAAA-AAAA")

    assert blocked.status_code == 429
    # A code expires while the owner waits, so the answer must not ask for it.
    assert "minute" not in blocked.json()["detail"]
    # It may be an old code, and only a new one helps then.
    assert "create a new one" in blocked.json()["detail"]

    code = new_code()

    assert reset(client, "AAAA-AAAA-AAAA-AAAA").status_code == 400
    assert reset(client, code).status_code == 204


@pytest.mark.parametrize("shared_address", [True, False])
def test_a_right_code_lets_the_owner_in_while_somebody_else_keeps_guessing(
    client: TestClient, owner: None, shared_address: bool
):
    code = new_code()

    # After the code was made, so its clean start is used up again.
    for number in range(limits.TOTAL_LIMIT + 1):
        guesser = client if shared_address else TestClient(client.app, client=(f"198.51.100.{number}", 1))
        last_guess = guesser.post("/api/auth/sign-in", json={"password": "wrong password"})
        last_code = reset(guesser, "AAAA-AAAA-AAAA-AAAA")

    assert (last_guess.status_code, last_code.status_code) == (429, 429)

    browser = TestClient(client.app, base_url="https://runback.test")

    assert reset(browser, code).status_code == 204
    assert browser.get("/api/app-info").status_code == 200

    # Also later, when the session has ended.
    browser.headers["X-CSRF-Token"] = browser.cookies["runback_csrf"]
    browser.post("/api/auth/sign-out")
    assert browser.post("/api/auth/sign-in", json={"password": NEW_PASSWORD}).status_code == 204


def test_guessing_the_password_does_not_block_a_change_by_the_owner(
    client: TestClient, owner: None, sign_in: SignIn
):
    browser = sign_in()

    for _attempt in range(limits.CLIENT_LIMIT + 1):
        guess = client.post("/api/auth/sign-in", json={"password": "wrong password"})

    assert guess.status_code == 429
    assert change(browser, PASSWORD).status_code == 204


def test_the_command_prints_a_code_that_is_not_stored_as_such(
    client: TestClient, db: Session, owner: None, capsys: pytest.CaptureFixture[str]
):
    assert print_reset_code() == 0

    code = capsys.readouterr().out.split()[2]
    events = db.scalars(select(ActivityEvent)).all()

    assert code.replace("-", "") not in str([(event.summary, event.changes) for event in events])
    assert reset(client, code).status_code == 204


def test_the_command_says_so_when_there_is_no_account(db: Session, capsys: pytest.CaptureFixture[str]):
    assert print_reset_code() == 1
    assert "not set up" in capsys.readouterr().err
