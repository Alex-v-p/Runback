"""What a browser may know before signing in."""

from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from runback.auth import limits, service
from runback.core.config import get_settings
from tests.auth.conftest import PASSWORD, Clock

SignIn = Callable[..., TestClient]


def status(client: TestClient) -> dict[str, Any]:
    body: dict[str, Any] = client.get("/api/auth/status").json()

    return body


def test_the_status_tells_how_far_setup_is(client: TestClient, db: Session):
    before = status(client)

    assert (before["setup_required"], before["setup_code"]) == (True, "usable")
    assert not before["setup_finished"]


def test_setup_is_finished_once_the_folders_were_chosen(client: TestClient, owner: None, db: Session):
    assert (status(client)["setup_code"], status(client)["setup_finished"]) == (None, False)

    service.mark_setup_finished(db)
    db.commit()

    assert status(client)["setup_finished"]


def test_a_pause_is_told_to_the_browser_it_holds_for(
    client: TestClient, owner: None, sign_in: SignIn, time: Clock
):
    known = sign_in()
    # Failures count from the last success of the address on.
    time.advance(seconds=1)

    for _attempt in range(limits.CLIENT_LIMIT):
        client.post("/api/auth/sign-in", json={"password": "wrong password"})

    assert status(client)["sign_in_pause_seconds"] == limits.WINDOW.total_seconds()
    assert status(known)["sign_in_pause_seconds"] is None


@pytest.mark.parametrize(
    ("days", "because"),
    [(31, "not_used")],
)
def test_a_browser_learns_why_its_sign_in_ended_by_itself(
    owner: None, sign_in: SignIn, time: Clock, days: int, because: str
):
    browser = sign_in()
    assert status(browser)["signed_out_because"] is None

    time.advance(days=days)

    assert status(browser)["signed_out_because"] == because


def test_a_browser_learns_that_another_one_signed_it_out(owner: None, sign_in: SignIn):
    here, there = sign_in(), sign_in()

    assert here.post("/api/auth/sessions/sign-out-others").status_code == 200

    assert status(there)["signed_out_because"] == "other_device"


def test_signing_out_the_others_later_does_not_change_why_one_ran_out(
    owner: None, sign_in: SignIn, time: Clock
):
    there = sign_in()
    time.advance(days=40)
    here = sign_in()

    assert here.post("/api/auth/sessions/sign-out-others").status_code == 200

    assert status(there)["signed_out_because"] == "not_used"


def test_a_shorter_idle_setting_holds_at_once(
    owner: None, sign_in: SignIn, time: Clock, monkeypatch: pytest.MonkeyPatch
):
    browser = sign_in()
    time.advance(days=2)

    monkeypatch.setenv("RUNBACK_SESSION_IDLE_DAYS", "1")
    get_settings.cache_clear()

    assert browser.get("/api/app-info").status_code == 401


def test_the_session_cookie_outlives_the_sign_in(client: TestClient, owner: None):
    response = client.post("/api/auth/sign-in", json={"password": PASSWORD})

    [session_cookie] = [
        item for item in response.headers.get_list("set-cookie") if item.startswith("runback_session=")
    ]
    assert f"Max-Age={120 * 24 * 60 * 60}" in session_cookie


def test_the_limit_that_came_first_is_the_reason_however_late_the_visit(
    owner: None, sign_in: SignIn, time: Clock
):
    browser = sign_in()

    time.advance(days=95)

    assert status(browser)["signed_out_because"] == "not_used"


def test_a_browser_in_use_learns_that_its_sign_in_grew_too_old(owner: None, sign_in: SignIn, time: Clock):
    browser = sign_in()

    for _visit in range(4):
        time.advance(days=23)
        browser.get("/api/app-info")

    assert status(browser)["signed_out_because"] == "too_old"
