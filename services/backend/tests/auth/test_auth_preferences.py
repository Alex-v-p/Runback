from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

SignIn = Callable[..., TestClient]


def test_the_theme_follows_the_account_to_another_browser(client: TestClient, owner: None, sign_in: SignIn):
    first = sign_in()
    assert first.get("/api/preferences").json() == {"theme": "system"}

    assert first.put("/api/preferences", json={"theme": "light"}).status_code == 200

    assert sign_in().get("/api/preferences").json() == {"theme": "light"}
    assert first.put("/api/preferences", json={"theme": "purple"}).status_code == 422


@pytest.mark.parametrize("body", [{}, {"thme": "dark"}, {"theme": "dark", "unknown": 1}])
def test_a_request_that_does_not_fit_changes_nothing(
    client: TestClient, owner: None, sign_in: SignIn, body: dict[str, object]
):
    browser = sign_in()
    browser.put("/api/preferences", json={"theme": "light"})

    assert browser.put("/api/preferences", json=body).status_code == 422
    assert browser.get("/api/preferences").json() == {"theme": "light"}
