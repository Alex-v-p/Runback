"""Signing out other devices, and checking a password change before it is made."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent
from runback.api.app import create_app
from runback.auth import limits, passwords, service
from runback.core.config import get_settings
from runback.core.db import session_scope
from tests.auth.conftest import PASSWORD, SETUP_TOKEN, Clock

SignIn = Callable[..., TestClient]

NEW_PASSWORD = "a different passphrase"


def check(browser: TestClient, current: str, new: str = NEW_PASSWORD):
    body = {"current_password": current, "new_password": new}

    return browser.post("/api/auth/password/check", json=body)


def test_all_other_devices_are_signed_out_with_one_line_and_its_parts(
    owner: None, sign_in: SignIn, db: Session
):
    here = sign_in()
    # The sign-in of the setup goes first, so that the count below is of these.
    here.post("/api/auth/sessions/sign-out-others")
    there, elsewhere = sign_in(), sign_in()

    ended = here.post("/api/auth/sessions/sign-out-others").json()["items"]

    assert len(ended) == 2
    assert here.get("/api/app-info").status_code == 200
    assert [browser.get("/api/app-info").status_code for browser in (there, elsewhere)] == [401, 401]

    events = list(db.scalars(select(ActivityEvent).order_by(ActivityEvent.id)))
    [_of_the_setup, parent] = [event for event in events if event.action == "auth.other_sessions_ended"]
    assert len([event for event in events if event.parent_event_id == parent.id]) == 2


def test_signing_out_others_with_none_leaves_no_line(owner: None, sign_in: SignIn, db: Session):
    here = sign_in()
    # The first call ends the sign-in of the setup.
    here.post("/api/auth/sessions/sign-out-others")

    assert here.post("/api/auth/sessions/sign-out-others").json() == {"items": []}

    query = select(ActivityEvent).where(ActivityEvent.action == "auth.other_sessions_ended")
    assert len(db.scalars(query).all()) == 1


def test_a_check_says_what_is_wrong_and_changes_nothing(owner: None, sign_in: SignIn):
    browser = sign_in()

    assert check(browser, "wrong password").json()["code"] == "wrong_password"
    assert check(browser, PASSWORD, PASSWORD).json()["code"] == "same_password"
    assert check(browser, PASSWORD, "x" * 201).json()["code"] == "password_too_long"
    assert check(browser, PASSWORD).status_code == 204

    assert browser.get("/api/app-info").status_code == 200
    sign_in(PASSWORD)


def test_the_same_password_is_not_told_to_somebody_who_does_not_know_it(owner: None, sign_in: SignIn):
    browser = sign_in()

    answer = check(browser, "wrong password", "wrong password")

    assert answer.json()["code"] == "wrong_password"


def test_checks_count_as_tries_of_the_password_change(committed_database: Engine):
    # Real commits: a refused request must not take the count back with it.
    browser = TestClient(create_app(), base_url="https://runback.test")
    browser.post("/api/auth/setup", json={"setup_token": SETUP_TOKEN, "password": PASSWORD})
    browser.headers["X-CSRF-Token"] = browser.cookies["runback_csrf"]

    for _attempt in range(limits.CLIENT_LIMIT):
        assert check(browser, "wrong password").status_code == 400

    assert check(browser, PASSWORD).status_code == 429

    body = {"current_password": PASSWORD, "new_password": NEW_PASSWORD}
    assert browser.post("/api/auth/password", json=body).status_code == 429


def test_signing_out_a_device_twice_counts_as_done(owner: None, sign_in: SignIn):
    here, there = sign_in(), sign_in()
    devices = there.get("/api/auth/sessions").json()["items"]
    [there_id] = [item["id"] for item in devices if item["current"]]

    assert here.delete(f"/api/auth/sessions/{there_id}").status_code == 204
    assert here.delete(f"/api/auth/sessions/{there_id}").status_code == 204


def test_a_device_that_ran_out_stays_signed_out_after_signing_out_the_others(
    owner: None, sign_in: SignIn, time: Clock, monkeypatch: pytest.MonkeyPatch
):
    old = sign_in()
    time.advance(days=3)
    here = sign_in()

    monkeypatch.setenv("RUNBACK_SESSION_IDLE_DAYS", "1")
    get_settings.cache_clear()
    here.post("/api/auth/sessions/sign-out-others")
    monkeypatch.setenv("RUNBACK_SESSION_IDLE_DAYS", "30")
    get_settings.cache_clear()

    assert old.get("/api/app-info").status_code == 401


def test_a_password_change_and_a_reset_at_the_same_moment_do_not_deadlock(
    committed_database: Engine, monkeypatch: pytest.MonkeyPatch
):
    """The change is held just after it took its locks, so that the reset runs into them."""
    app = create_app()
    browser = TestClient(app, base_url="https://runback.test", raise_server_exceptions=False)
    browser.post("/api/auth/setup", json={"setup_token": SETUP_TOKEN, "password": PASSWORD})
    browser.headers["X-CSRF-Token"] = browser.cookies["runback_csrf"]

    with session_scope() as db:
        code = service.create_reset_code(db)

    locked, release = Event(), Event()
    matches = passwords.password_matches

    def held(password_hash: str, password: str) -> bool:
        locked.set()
        release.wait(timeout=10)

        return matches(password_hash, password)

    monkeypatch.setattr(passwords, "password_matches", held)
    other = TestClient(app, base_url="https://runback.test", raise_server_exceptions=False)
    change = {"current_password": PASSWORD, "new_password": NEW_PASSWORD}
    reset = {"code": code, "new_password": NEW_PASSWORD}

    with ThreadPoolExecutor(max_workers=2) as pool:
        changing = pool.submit(browser.post, "/api/auth/password", json=change)
        assert locked.wait(timeout=10)
        resetting = pool.submit(other.post, "/api/auth/reset-password", json=reset)
        # Long enough for the reset to reach the lock it has to wait for.
        Event().wait(timeout=1)
        release.set()

        statuses = [changing.result(timeout=20).status_code, resetting.result(timeout=20).status_code]

    assert all(status < 500 for status in statuses), statuses
