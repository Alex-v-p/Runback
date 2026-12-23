"""What ends up in the log when code fails on private values."""

import io
import logging
from collections.abc import Callable, Iterator

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict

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


def log_failure(error: Exception) -> None:
    try:
        raise error
    except Exception:
        logging.getLogger("runback.test").exception("Failed")


def test_errors_that_refer_to_each_other_are_logged_once(log: io.StringIO):
    first = ValueError("first")
    second = ValueError("second")
    first.__cause__ = second
    second.__cause__ = first

    log_failure(first)

    assert log.getvalue().count("ValueError: first") == 1
    assert log.getvalue().count("ValueError: second") == 1


def test_an_error_that_is_its_own_cause_is_logged(log: io.StringIO):
    error = ValueError("first")
    error.__cause__ = error

    log_failure(error)

    assert log.getvalue().count("ValueError: first") == 1


class StrictSearch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limits: dict[str, SavedSearch] = {}


@pytest.mark.parametrize(
    ("values", "place"),
    [
        ({"private-words": 1}, "<hidden> (extra_forbidden)"),
        # Also when the rejected key happens to be the name of a field elsewhere.
        ({"limit": 1}, "<hidden> (extra_forbidden)"),
        ({"limits": {"private-words": {"limit": "x"}}}, "limits.<hidden>.limit (int_parsing)"),
    ],
    ids=["extra key", "extra key with a known name", "key of a dict"],
)
def test_rejected_keys_stay_out_of_a_traceback(log: io.StringIO, values: dict, place: str):
    try:
        StrictSearch.model_validate(values)
    except ValueError as error:
        log_failure(error)

    assert f": {place}\n" in log.getvalue()
    assert "private-words" not in log.getvalue()


def test_notes_are_logged_except_those_of_a_validation_error(log: io.StringIO):
    error = RuntimeError("could not read the search")
    error.add_note("while opening the page")

    try:
        SavedSearch.model_validate(UNREADABLE)
    except ValueError as invalid:
        invalid.add_note(UNREADABLE["limit"])
        error.__cause__ = invalid

    log_failure(error)

    assert "while opening the page" in log.getvalue()
    assert "private-words" not in log.getvalue()


def test_a_syntax_error_is_logged_with_its_place(log: io.StringIO):
    log_failure(SyntaxError("invalid syntax", ("settings.py", 7, 1, "limit = = 1")))

    assert 'File "settings.py", line 7' in log.getvalue()


def test_an_error_without_a_readable_text_is_still_logged(log: io.StringIO):
    class UnreadableError(Exception):
        def __str__(self) -> str:
            raise ValueError("no text")

    log_failure(UnreadableError())

    assert "Failed" in log.getvalue()
    assert "UnreadableError" in log.getvalue()
