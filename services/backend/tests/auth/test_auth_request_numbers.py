"""The same request number twice: answered again, not done again, and only for its own sender."""

from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import Engine, func, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from runback import features
from runback.activity.models import ActivityEvent
from runback.api import request_numbers
from runback.api.app import create_app
from runback.api.request_numbers import REQUEST_NUMBER_HEADER
from runback.auth import service
from runback.auth.models import AuthSession
from runback.core import request_results
from runback.core.db import session_scope
from runback.core.errors import Conflict
from runback.core.models import RequestResult
from tests.auth.conftest import PASSWORD, SETUP_TOKEN, Clock

SignIn = Callable[..., TestClient]


class Order(BaseModel):
    name: str


class Counter:
    def __init__(self) -> None:
        self.runs = 0
        self.fail = False
        self.started = Event()
        self.release = Event()
        self.release.set()


@pytest.fixture
def counter(monkeypatch: pytest.MonkeyPatch) -> Iterator[Counter]:
    """A route that counts how often it really runs."""
    counted = Counter()
    router = APIRouter()

    @router.post("/count")
    def count(body: Order) -> dict[str, int]:
        counted.started.set()
        counted.release.wait(timeout=10)
        counted.runs += 1

        if counted.fail:
            raise Conflict("Not now.", code="not_now")

        return {"run": counted.runs}

    monkeypatch.setattr("runback.api.app.ROUTERS", [*features.ROUTERS, router])

    yield counted


def numbered(number: str) -> dict[str, str]:
    return {REQUEST_NUMBER_HEADER: number}


def press(browser: TestClient, number: str, name: str = "one"):
    return browser.post("/api/count", json={"name": name}, headers=numbered(number))


def test_a_repeat_gets_the_first_answer_and_runs_nothing(counter: Counter, owner: None, sign_in: SignIn):
    browser = sign_in()
    number = uuid4().hex

    first, second = press(browser, number), press(browser, number)

    assert (first.status_code, first.json()) == (second.status_code, second.json()) == (200, {"run": 1})
    assert counter.runs == 1


def test_a_request_without_a_number_runs_each_time(counter: Counter, owner: None, sign_in: SignIn):
    browser = sign_in()

    browser.post("/api/count", json={"name": "one"})
    browser.post("/api/count", json={"name": "one"})

    assert counter.runs == 2


def test_after_a_refusal_the_number_may_run_again(counter: Counter, owner: None, sign_in: SignIn):
    browser = sign_in()
    number = uuid4().hex
    counter.fail = True
    assert press(browser, number).status_code == 409

    counter.fail = False

    assert press(browser, number).json() == {"run": 2}


def test_a_number_holds_for_one_session_and_one_contents(counter: Counter, owner: None, sign_in: SignIn):
    browser, other = sign_in(), sign_in()
    number = uuid4().hex
    press(browser, number)

    assert press(browser, number, name="two").json()["code"] == "request_number_used"
    assert press(other, number).json()["code"] == "request_number_used"
    assert counter.runs == 1


def test_a_kept_answer_needs_the_sign_in(counter: Counter, owner: None, sign_in: SignIn):
    browser = sign_in()
    number = uuid4().hex
    press(browser, number)
    kept_cookies = dict(browser.cookies)

    browser.post("/api/auth/sign-out")
    browser.cookies.update(kept_cookies)

    assert press(browser, number).status_code == 401


def test_a_kept_answer_needs_the_csrf_token(counter: Counter, owner: None, sign_in: SignIn):
    browser = sign_in()
    number = uuid4().hex
    press(browser, number)

    del browser.headers["X-CSRF-Token"]

    assert press(browser, number).status_code == 403


def test_an_answer_is_kept_for_fifteen_minutes(counter: Counter, owner: None, sign_in: SignIn, time: Clock):
    browser = sign_in()
    number = uuid4().hex
    press(browser, number)

    time.advance(minutes=15)

    assert press(browser, number).json() == {"run": 2}


def test_a_number_from_before_a_restart_is_not_run_again(
    counter: Counter, owner: None, sign_in: SignIn, monkeypatch: pytest.MonkeyPatch
):
    browser = sign_in()
    number = uuid4().hex
    press(browser, number)

    monkeypatch.setattr(request_results, "_KEY_ID", "restarted")

    assert press(browser, number).json()["code"] == "request_result_unknown"
    assert counter.runs == 1


def test_a_wrong_number_is_refused(counter: Counter, owner: None, sign_in: SignIn):
    assert press(sign_in(), "not-a-number").json()["code"] == "invalid_request_number"
    assert counter.runs == 0


@pytest.mark.parametrize("fails", [False, True])
def test_a_second_request_waits_for_the_first(committed_database: Engine, counter: Counter, fails: bool):
    client = TestClient(create_app(), base_url="https://runback.test")
    client.post("/api/auth/setup", json={"setup_token": SETUP_TOKEN, "password": PASSWORD})
    client.headers["X-CSRF-Token"] = client.cookies["runback_csrf"]
    number = uuid4().hex
    counter.release.clear()
    counter.fail = fails

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(press, client, number)
        assert counter.started.wait(timeout=10)
        second = pool.submit(press, client, number)
        # Long enough for the second to have looked at the claim of the first.
        assert not Event().wait(timeout=1) and not second.done()
        counter.release.set()

        answers = [first.result(timeout=20), second.result(timeout=20)]

    if fails:
        # Nothing was kept, so the second runs it once more.
        assert [answer.status_code for answer in answers] == [409, 409]
        assert counter.runs == 2
    else:
        assert [answer.json() for answer in answers] == [{"run": 1}, {"run": 1}]
        assert counter.runs == 1


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/auth/sign-in", {"password": PASSWORD}),
        ("/api/auth/setup", {"setup_token": SETUP_TOKEN, "password": PASSWORD}),
    ],
)
def test_a_repeated_sign_in_replaces_the_first_one(
    client: TestClient, db: Session, path: str, body: dict[str, str]
):
    if path == "/api/auth/sign-in":
        client.post("/api/auth/setup", json={"setup_token": SETUP_TOKEN, "password": PASSWORD})

    before = db.scalars(select(func.count()).select_from(ActivityEvent)).one()
    number = uuid4().hex

    first = client.post(path, json=body, headers=numbered(number))
    second = client.post(path, json=body, headers=numbered(number))
    third = client.post(path, json=body, headers=numbered(number))

    assert (first.status_code, second.status_code, third.status_code) == (204, 204, 204)
    assert client.get("/api/app-info").status_code == 200
    assert first.cookies["runback_session"] != second.cookies["runback_session"]

    active = db.scalars(select(AuthSession).where(AuthSession.revoked_at.is_(None))).all()
    # The one of the setup beforehand, when signing in, and the replacement.
    assert len(active) == (2 if path == "/api/auth/sign-in" else 1)
    assert db.scalar(select(func.count()).select_from(ActivityEvent)) == before + 1


def test_a_repeated_reset_signs_in_without_a_wrong_code(client: TestClient, db: Session):
    client.post("/api/auth/setup", json={"setup_token": SETUP_TOKEN, "password": PASSWORD})

    with session_scope() as session:
        code = service.create_reset_code(session)

    body = {"code": code, "new_password": "a different passphrase"}
    number = uuid4().hex

    first = client.post("/api/auth/reset-password", json=body, headers=numbered(number))
    second = client.post("/api/auth/reset-password", json=body, headers=numbered(number))

    assert (first.status_code, second.status_code) == (204, 204)
    assert client.get("/api/app-info").status_code == 200


def test_nothing_secret_is_kept(client: TestClient, db: Session):
    body = {"setup_token": SETUP_TOKEN, "password": PASSWORD}
    response = client.post("/api/auth/setup", json=body, headers=numbered(uuid4().hex))

    stored = db.scalars(select(RequestResult)).one()
    kept = f"{stored.route} {stored.body_hash} {stored.answer}"

    for secret in (SETUP_TOKEN, PASSWORD, *response.cookies.values()):
        assert secret not in kept


def database_fault(*_args: object, **_kwargs: object) -> None:
    raise OperationalError("statement", None, Exception("connection lost"))


def test_a_change_that_failed_while_the_database_was_away_runs_again(
    counter: Counter, owner: None, sign_in: SignIn, monkeypatch: pytest.MonkeyPatch
):
    browser = sign_in()
    number = uuid4().hex
    counter.fail = True

    with monkeypatch.context() as away:
        away.setattr(request_results, "forget", database_fault)
        press(browser, number)

    counter.fail = False

    assert press(browser, number).json() == {"run": 2}


def test_a_change_that_was_saved_is_answered_though_its_answer_could_not_be_stored(
    counter: Counter, owner: None, sign_in: SignIn, monkeypatch: pytest.MonkeyPatch
):
    browser = sign_in()
    number = uuid4().hex

    with monkeypatch.context() as away:
        away.setattr(request_results, "finish", database_fault)
        assert press(browser, number).status_code == 200

    assert [press(browser, number).json() for _attempt in range(2)] == [{"run": 1}, {"run": 1}]
    assert counter.runs == 1


@pytest.mark.parametrize("restarted", [False, True])
def test_a_saved_change_without_an_answer_is_never_done_again(
    counter: Counter, owner: None, sign_in: SignIn, monkeypatch: pytest.MonkeyPatch, restarted: bool
):
    browser = sign_in()
    number = uuid4().hex

    with monkeypatch.context() as away:
        away.setattr(request_results, "finish", database_fault)
        away.setattr(request_results, "keep_for_later", lambda *_args, **_kwargs: None)
        press(browser, number)

    if restarted:
        monkeypatch.setattr(request_results, "_KEY_ID", "restarted")

    assert press(browser, number).json()["code"] == "request_saved"
    assert counter.runs == 1


def test_a_change_that_a_stopped_server_never_saved_runs_after_the_restart(
    counter: Counter, owner: None, sign_in: SignIn, monkeypatch: pytest.MonkeyPatch
):
    browser = sign_in()
    number = uuid4().hex
    counter.fail = True

    with monkeypatch.context() as away:
        away.setattr(request_results, "forget", database_fault)
        press(browser, number)

    counter.fail = False
    monkeypatch.setattr(request_results, "_KEY_ID", "restarted")

    assert press(browser, number).json() == {"run": 2}


def test_a_change_that_was_never_saved_runs_with_other_contents(
    counter: Counter, owner: None, sign_in: SignIn, monkeypatch: pytest.MonkeyPatch
):
    browser = sign_in()
    number = uuid4().hex
    counter.fail = True

    # Broke off halfway: the row could not be removed either.
    with monkeypatch.context() as away:
        away.setattr(request_results, "forget", database_fault)
        press(browser, number)

    counter.fail = False

    assert press(browser, number, name="two").json() == {"run": 2}


def test_a_first_try_that_is_still_saving_is_waited_for(committed_database: Engine):
    number = uuid4()
    body_hash = request_results.fingerprint(session_id=None, route="POST /x", query=b"", body=b"")
    assert request_results.claim(number, "POST /x", body_hash).outcome == "claimed"
    mark = update(RequestResult).where(RequestResult.id == number).values(finished_at=func.now())

    with committed_database.connect() as first_try, first_try.begin():
        first_try.execute(mark)

        assert request_results.claim(number, "POST /x", body_hash).outcome == "running"

    assert request_results.claim(number, "POST /x", body_hash).outcome == "saved"


def test_a_repeat_is_told_before_the_page_gives_up_that_the_first_still_runs(
    committed_database: Engine, counter: Counter, monkeypatch: pytest.MonkeyPatch
):
    assert request_numbers.WAIT_SECONDS < 10
    monkeypatch.setattr(request_numbers, "WAIT_SECONDS", 0.5)
    client = TestClient(create_app(), base_url="https://runback.test")
    client.post("/api/auth/setup", json={"setup_token": SETUP_TOKEN, "password": PASSWORD})
    client.headers["X-CSRF-Token"] = client.cookies["runback_csrf"]
    number = uuid4().hex
    counter.release.clear()

    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(press, client, number)
        assert counter.started.wait(timeout=10)

        assert press(client, number).json()["code"] == "request_still_running"

        counter.release.set()
        assert first.result(timeout=20).json() == {"run": 1}

    assert counter.runs == 1


def test_a_repeated_sign_in_that_the_owner_ended_gets_its_own_line(client: TestClient, db: Session):
    client.post("/api/auth/setup", json={"setup_token": SETUP_TOKEN, "password": PASSWORD})
    body = {"password": PASSWORD}
    number = uuid4().hex
    client.post("/api/auth/sign-in", json=body, headers=numbered(number))
    kept_since = db.scalars(select(RequestResult.finished_at)).one()

    owner_browser = TestClient(client.app, base_url="https://runback.test")
    owner_browser.post("/api/auth/sign-in", json=body)
    owner_browser.headers["X-CSRF-Token"] = owner_browser.cookies["runback_csrf"]
    owner_browser.post("/api/auth/sessions/sign-out-others")
    sign_ins = select(func.count()).where(ActivityEvent.action == "auth.sign_in")
    before = db.scalars(sign_ins).one()

    assert client.post("/api/auth/sign-in", json=body, headers=numbered(number)).status_code == 204

    assert db.scalars(sign_ins).one() == before + 1
    # A repeat does not keep the number any longer.
    assert db.scalars(select(RequestResult.finished_at)).one() == kept_since
