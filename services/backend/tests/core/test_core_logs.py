"""What ends up in the log when code fails on private values."""

import io
import logging
from collections.abc import Callable, Iterator

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import BaseModel

from runback.api.app import create_app
from runback.core.logs import PrivateFormatter, configure_logging


class SavedSearch(BaseModel):
    limit: int


# Not written inside the functions below: a traceback also quotes the lines of code.
UNREADABLE = {"limit": "private-words"}


@pytest.fixture
def log() -> Iterator[io.StringIO]:
    """The log as the containers write it."""
    output = io.StringIO()
    handler = logging.StreamHandler(output)
    handler.setFormatter(PrivateFormatter())
    root = logging.getLogger()
    root.addHandler(handler)

    yield output

    root.removeHandler(handler)


def fail_in_service_code() -> None:
    try:
        SavedSearch.model_validate(UNREADABLE)
    except ValueError as error:
        raise RuntimeError("could not read the search") from error


def fail_in_a_group() -> None:
    try:
        SavedSearch.model_validate(UNREADABLE)
    except ValueError as error:
        raise ExceptionGroup("several", [error]) from None


@pytest.mark.parametrize("fail", [fail_in_service_code, fail_in_a_group])
def test_rejected_values_stay_out_of_a_traceback(log: io.StringIO, fail: Callable[[], None]):
    try:
        fail()
    except Exception:
        logging.getLogger("runback.test").exception("Failed")

    assert "private-words" not in log.getvalue()
    assert "limit (int_parsing)" in log.getvalue()
    assert fail.__name__ in log.getvalue()


def test_a_response_that_does_not_fit_its_model_is_logged_without_its_values(log: io.StringIO, monkeypatch):
    router = APIRouter()

    @router.get("/saved-search", response_model=SavedSearch)
    def saved_search() -> dict[str, str]:
        return UNREADABLE

    monkeypatch.setattr("runback.api.app.PUBLIC_ROUTERS", [router])
    client = TestClient(create_app(), raise_server_exceptions=False)

    assert client.get("/api/saved-search").status_code == 500
    assert "private-words" not in log.getvalue()
    assert "response.limit (int_parsing)" in log.getvalue()


def test_the_server_logs_through_the_same_formatter(monkeypatch):
    server_logger = logging.getLogger("uvicorn")
    monkeypatch.setattr(server_logger, "handlers", [logging.NullHandler()])
    monkeypatch.setattr(server_logger, "propagate", False)

    configure_logging()

    assert server_logger.handlers == []
    assert server_logger.propagate
