"""Which browser and sign-in the events about signing in keep."""

from collections.abc import Callable

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent
from runback.auth.models import AuthSession
from tests.auth.conftest import PASSWORD

FIREFOX = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Firefox/140.0"}

SignIn = Callable[..., TestClient]


def events(db: Session, action: str) -> list[ActivityEvent]:
    query = select(ActivityEvent).where(ActivityEvent.action == action).order_by(ActivityEvent.id)

    return list(db.scalars(query))


def test_signing_in_names_the_browser_and_its_sign_in(client: TestClient, owner: None, db: Session):
    client.post("/api/auth/sign-in", json={"password": PASSWORD}, headers=FIREFOX)
    newest = db.scalars(select(AuthSession).order_by(AuthSession.id.desc())).first()

    [event] = events(db, "auth.sign_in")
    assert newest is not None
    assert (event.device_label, event.auth_session_id) == ("Firefox on Linux", newest.id)


def test_a_wrong_password_failed_and_names_the_browser(client: TestClient, owner: None, db: Session):
    client.post("/api/auth/sign-in", json={"password": "not the password"}, headers=FIREFOX)

    [event] = events(db, "auth.sign_in")
    assert (event.outcome, event.actor_type) == ("failed", "app")
    assert (event.device_label, event.auth_session_id) == ("Firefox on Linux", None)


def test_ending_another_device_names_both(owner: None, sign_in: SignIn, db: Session):
    here, there = sign_in(), sign_in()
    sessions = there.get("/api/auth/sessions").json()["items"]
    [here_id] = [item["id"] for item in here.get("/api/auth/sessions").json()["items"] if item["current"]]
    [there_id] = [item["id"] for item in sessions if item["current"]]

    assert here.delete(f"/api/auth/sessions/{there_id}").status_code == 204

    [event] = events(db, "auth.session_ended")
    assert str(event.auth_session_id) == here_id
    assert event.facts and event.facts["signed_out"][0]["id"] == there_id
    db.expire_all()
    ended = {str(item.id): item.end_reason for item in db.scalars(select(AuthSession))}
    assert (ended[there_id], ended[here_id]) == ("other_device", None)


def test_a_new_password_tells_which_devices_were_signed_out(owner: None, sign_in: SignIn, db: Session):
    here = sign_in()
    sign_in()
    before = {item["id"] for item in here.get("/api/auth/sessions").json()["items"]}

    changed = here.post(
        "/api/auth/password", json={"current_password": PASSWORD, "new_password": "a different passphrase"}
    )

    assert changed.status_code == 204
    [event] = events(db, "auth.password_changed")
    assert event.facts and {item["id"] for item in event.facts["signed_out"]} == before
