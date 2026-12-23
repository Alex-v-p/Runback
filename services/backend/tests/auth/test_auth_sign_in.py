from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent
from runback.auth import known_devices, limits
from runback.auth.models import AuthSession
from runback.core.config import get_settings
from tests.auth.conftest import PASSWORD, SETUP_TOKEN, Clock

SignIn = Callable[..., TestClient]


def try_sign_in(client: TestClient, password: str, address: str | None = None):
    browser = client if address is None else TestClient(client.app, client=(address, 1234))

    return browser.post("/api/auth/sign-in", json={"password": password})


def test_the_cookies_are_private_and_new_on_every_sign_in(client: TestClient, owner: None):
    first = try_sign_in(client, PASSWORD)
    first_token = client.cookies["runback_session"]
    try_sign_in(client, PASSWORD)

    session_cookie, csrf_cookie, device_cookie = first.headers.get_list("set-cookie")

    assert client.cookies["runback_session"] != first_token
    assert {"httponly", "secure", "samesite=strict"} <= attributes(session_cookie)
    assert {"secure", "samesite=strict"} <= attributes(csrf_cookie)
    assert {"httponly", "secure", "samesite=strict", "path=/api/auth"} <= attributes(device_cookie)
    assert "httponly" not in attributes(csrf_cookie)
    assert "domain=" not in (session_cookie + csrf_cookie + device_cookie).lower()
    assert "max-age=" in session_cookie.lower()


def attributes(cookie: str) -> set[str]:
    return {part.strip().lower() for part in cookie.split(";")}


def test_a_wrong_password_and_no_account_answer_alike(client: TestClient, db: Session):
    without_account = try_sign_in(client, PASSWORD).json()
    client.post("/api/auth/setup", json={"setup_token": SETUP_TOKEN, "password": PASSWORD})
    with_account = try_sign_in(client, "not the password").json()

    assert without_account["code"] == with_account["code"] == "sign_in_failed"
    assert without_account["detail"] == with_account["detail"]


def test_sign_out_ends_this_session_only(client: TestClient, owner: None, sign_in: SignIn):
    leaving = sign_in()
    staying = sign_in()
    old_token = leaving.cookies["runback_session"]

    assert leaving.post("/api/auth/sign-out").status_code == 204

    leaving.cookies.set("runback_session", old_token)
    assert leaving.get("/api/app-info").status_code == 401
    assert staying.get("/api/app-info").status_code == 200


def test_sign_out_needs_the_csrf_token(client: TestClient, owner: None, sign_in: SignIn):
    browser = sign_in()
    del browser.headers["X-CSRF-Token"]

    assert browser.post("/api/auth/sign-out").json()["code"] == "csrf_failed"
    assert browser.get("/api/app-info").status_code == 200


def test_another_device_can_be_signed_out(client: TestClient, owner: None, sign_in: SignIn):
    here = sign_in()
    there = sign_in()
    devices = here.get("/api/auth/sessions").json()["items"]
    newest = max((device for device in devices if not device["current"]), key=lambda d: d["signed_in_at"])

    # Setup's own session and the two sign-ins.
    assert len(devices) == 3
    assert here.delete(f"/api/auth/sessions/{newest['id']}").status_code == 204
    assert len(here.get("/api/auth/sessions").json()["items"]) == 2
    assert here.get("/api/app-info").status_code == 200
    assert there.get("/api/app-info").status_code == 401


def test_a_session_that_is_not_used_ends(client: TestClient, owner: None, sign_in: SignIn, time: Clock):
    browser = sign_in()

    time.advance(days=29)
    assert browser.get("/api/app-info").status_code == 200

    time.advance(days=29)
    assert browser.get("/api/app-info").status_code == 200

    time.advance(days=30, seconds=1)
    assert browser.get("/api/app-info").status_code == 401


def test_a_session_ends_after_its_longest_life_even_in_steady_use(
    client: TestClient, owner: None, sign_in: SignIn, time: Clock
):
    browser = sign_in()

    for _week in range(12):
        time.advance(days=7)
        assert browser.get("/api/app-info").status_code == 200

    time.advance(days=6, seconds=1)
    assert browser.get("/api/app-info").status_code == 401


def test_use_is_written_at_most_every_few_minutes(
    client: TestClient, db: Session, owner: None, sign_in: SignIn, time: Clock
):
    browser = sign_in()
    started = time.now

    time.advance(minutes=1)
    browser.get("/api/app-info")
    assert last_seen(db) == started

    time.advance(minutes=5)
    browser.get("/api/app-info")
    assert last_seen(db) == time.now


def last_seen(db: Session):
    return db.scalar(select(AuthSession.last_seen_at).order_by(AuthSession.created_at.desc()).limit(1))


def test_too_many_wrong_passwords_block_that_address_for_a_while(
    client: TestClient, owner: None, time: Clock
):
    for _attempt in range(limits.CLIENT_LIMIT):
        assert try_sign_in(client, "wrong password").status_code == 401

    blocked = try_sign_in(client, PASSWORD)

    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) == limits.WINDOW.total_seconds()

    time.advance(minutes=15, seconds=1)
    assert try_sign_in(client, PASSWORD).status_code == 204


def test_changing_the_address_does_not_escape_the_limit(client: TestClient, owner: None, time: Clock):
    for number in range(limits.TOTAL_LIMIT):
        # The header is not read by the app itself, so it cannot reset the count either.
        client.headers["X-Forwarded-For"] = f"203.0.113.{number}"
        assert try_sign_in(client, "wrong password", address=f"198.51.100.{number}").status_code == 401

    assert try_sign_in(client, PASSWORD, address="192.0.2.1").status_code == 429

    time.advance(minutes=5, seconds=1)
    assert try_sign_in(client, PASSWORD, address="192.0.2.1").status_code == 204


def test_guessing_from_the_same_address_does_not_block_a_browser_that_signed_in_before(
    client: TestClient, owner: None, sign_in: SignIn, time: Clock
):
    known = sign_in()
    known.post("/api/auth/sign-out")

    # Longer than every window, with each free try taken at once.
    for _minute in range(30):
        while try_sign_in(client, "wrong password").status_code == 401:
            pass

        time.advance(minutes=1)

    assert try_sign_in(client, PASSWORD).status_code == 429
    assert try_sign_in(known, PASSWORD).status_code == 204


def test_a_known_browser_is_limited_too(client: TestClient, owner: None, sign_in: SignIn):
    known = sign_in()

    for _attempt in range(limits.CLIENT_LIMIT):
        assert try_sign_in(known, "wrong password").status_code == 401

    assert try_sign_in(known, PASSWORD).status_code == 429
    # Its tries do not count for other browsers.
    assert try_sign_in(client, PASSWORD).status_code == 204


def test_a_made_up_device_cookie_gives_no_extra_tries(client: TestClient, owner: None):
    codes = []

    for number in range(limits.CLIENT_LIMIT + 1):
        response = client.post(
            "/api/auth/sign-in",
            json={"password": "wrong password"},
            headers={"Cookie": f"runback_device=made-up-{number}"},
        )
        codes.append(response.status_code)

    assert codes == [401] * limits.CLIENT_LIMIT + [429]


def test_a_browser_is_forgotten_a_year_after_its_last_sign_in(
    client: TestClient, db: Session, owner: None, sign_in: SignIn, time: Clock
):
    token = sign_in().cookies["runback_device"]
    assert known_devices.find(db, token) is not None

    time.advance(days=365)
    assert known_devices.find(db, token) is None


def test_parallel_guesses_cannot_pass_the_limit(committed_database: Engine, client: TestClient):
    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(lambda _: try_sign_in(client, "wrong password").status_code, range(12)))

    assert codes.count(401) == limits.CLIENT_LIMIT
    assert codes.count(429) == 12 - limits.CLIENT_LIMIT


def test_a_form_from_another_site_is_not_read_as_a_sign_in(client: TestClient, owner: None):
    for _attempt in range(limits.CLIENT_LIMIT):
        response = client.post(
            "/api/auth/sign-in", content='{"password": "guess"}', headers={"Content-Type": "text/plain"}
        )
        assert response.status_code == 422

    assert try_sign_in(client, PASSWORD).status_code == 204


def test_sign_ins_are_recorded_without_the_password(client: TestClient, db: Session, owner: None):
    for _attempt in range(limits.CLIENT_LIMIT):
        try_sign_in(client, "wrong password")

    try_sign_in(client, "wrong password")
    try_sign_in(client, "wrong password")

    events = db.scalars(select(ActivityEvent).where(ActivityEvent.action != "auth.setup")).all()
    actions = [event.action for event in events]

    assert actions.count("auth.sign_in") == limits.CLIENT_LIMIT
    assert actions.count("auth.attempts_blocked") == 1
    assert "wrong password'" not in str([(event.summary, event.changes) for event in events])


def test_plain_http_demo_setting_drops_the_secure_flag(
    client: TestClient, owner: None, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("RUNBACK_COOKIE_SECURE", "false")
    get_settings.cache_clear()

    response = try_sign_in(client, PASSWORD)

    assert not client.get("/api/auth/status").json()["secure_cookies"]
    assert all("secure" not in attributes(cookie) for cookie in response.headers.get_list("set-cookie"))
