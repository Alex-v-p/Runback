from collections.abc import Callable

from fastapi.testclient import TestClient

SignIn = Callable[..., TestClient]


def test_the_theme_follows_the_account_to_another_browser(client: TestClient, owner: None, sign_in: SignIn):
    first = sign_in()
    assert first.get("/api/preferences").json() == {"theme": "system"}

    assert first.put("/api/preferences", json={"theme": "light"}).status_code == 200

    assert sign_in().get("/api/preferences").json() == {"theme": "light"}
    assert first.put("/api/preferences", json={"theme": "purple"}).status_code == 422
