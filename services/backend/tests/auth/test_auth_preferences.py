from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from runback.auth.preferences import PREFERENCES_KEY
from runback.core.models import AppSetting

SignIn = Callable[..., TestClient]


def test_the_theme_follows_the_account_to_another_browser(client: TestClient, owner: None, sign_in: SignIn):
    first = sign_in()
    assert first.get("/api/preferences").json()["theme"] == "dark"

    assert first.put("/api/preferences", json={"theme": "light"}).status_code == 200

    assert sign_in().get("/api/preferences").json()["theme"] == "light"
    assert first.put("/api/preferences", json={"theme": "purple"}).status_code == 422


@pytest.mark.parametrize("body", [{}, {"thme": "dark"}, {"theme": "dark", "unknown": 1}, {"theme": None}])
def test_a_request_that_does_not_fit_changes_nothing(
    client: TestClient, owner: None, sign_in: SignIn, body: dict[str, object]
):
    browser = sign_in()
    browser.put("/api/preferences", json={"theme": "light"})

    assert browser.put("/api/preferences", json=body).status_code == 422
    assert browser.get("/api/preferences").json()["theme"] == "light"


def test_each_setting_is_changed_on_its_own(client: TestClient, owner: None, sign_in: SignIn):
    browser = sign_in()
    browser.put("/api/preferences", json={"theme": "light"})

    saved = browser.put("/api/preferences", json={"single_keys": False, "pdf_fit": "page"}).json()

    assert (saved["theme"], saved["single_keys"], saved["pdf_fit"]) == ("light", False, "page")
    assert saved["keep_messages"] is False


def test_an_account_from_before_dark_keeps_following_the_device(
    client: TestClient, owner: None, sign_in: SignIn, db: Session
):
    # What the migration wrote for accounts that existed already.
    db.get_one(AppSetting, PREFERENCES_KEY).value = {"theme": "system"}
    db.commit()
    browser = sign_in()

    assert browser.put("/api/preferences", json={"keep_messages": True}).json()["theme"] == "system"
