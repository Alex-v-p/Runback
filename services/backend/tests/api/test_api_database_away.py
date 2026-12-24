"""A database that does not answer is said plainly, not as a fault of the app."""

import pytest
from fastapi.testclient import TestClient

from runback.api.app import create_app
from runback.api.security import SESSION_COOKIE
from runback.core.db import configure_database, create_database_engine


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/api/app-info", None),
        ("POST", "/api/auth/sign-in", {"password": "correct horse battery"}),
        # Refused by the middleware that runs before the routes.
        ("POST", "/api/auth/sign-out", None),
    ],
)
def test_every_call_says_that_the_database_is_away(method: str, path: str, body: dict[str, str] | None):
    # Nothing listens on port 1.
    configure_database(create_database_engine("postgresql+psycopg://nobody@127.0.0.1:1/none"))
    client = TestClient(create_app(), raise_server_exceptions=False)
    client.cookies.set(SESSION_COOKIE, "any")

    response = client.request(method, path, json=body)

    assert (response.status_code, response.json()["code"]) == (503, "database_unavailable")
