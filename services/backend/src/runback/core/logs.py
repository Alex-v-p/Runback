"""Logging of the API and the worker: to standard error, where Docker collects it.

Never log a query string, search words, note text, credentials or cookies.
"""

import logging
import traceback
from collections.abc import Sequence
from types import TracebackType
from typing import Any

from fastapi.exceptions import ValidationException
from pydantic import BaseModel, ValidationError

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"

# Uvicorn also logs an exception that the API already logged, through a handler of its own.
SERVER_LOGGERS = ("uvicorn", "uvicorn.error")

# How FastAPI starts the path to a value.
REQUEST_PARTS = {"body", "cookie", "header", "path", "query", "response"}

HIDDEN = "<hidden>"

type ExceptionInfo = tuple[type[BaseException], BaseException, TracebackType | None] | tuple[None, None, None]


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(PrivateFormatter(LOG_FORMAT))
    logging.basicConfig(level=logging.INFO, handlers=[handler])

    for name in SERVER_LOGGERS:
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True


class PrivateFormatter(logging.Formatter):
    """Leaves the rejected values out of validation errors: they can be note text or search words."""

    def format(self, record: logging.LogRecord) -> str:
        # Logging keeps the traceback as text on the record. Another handler may have made that text.
        record.exc_text = None

        return super().format(record)

    def formatException(self, ei: ExceptionInfo) -> str:
        error = ei[1]

        if error is None:
            return ""

        described = traceback.TracebackException.from_exception(error)
        _hide_rejected_values(described, error)

        return "".join(described.format()).rstrip("\n")


def _hide_rejected_values(described: traceback.TracebackException, error: BaseException) -> None:
    """Replaces the text of every validation error among the error, its causes and its group members."""
    remaining = [(described, error)]

    # Ends for errors that refer to each other: the description leaves out what it already holds.
    while remaining:
        description, original = remaining.pop()

        if isinstance(original, (ValidationError, ValidationException)):
            # Python has no public way to change this text. The tests notice when the name changes.
            description._str = _name_problems(original)  # type: ignore[attr-defined]
            description.__notes__ = []

        for next_description, next_original in (
            (description.__cause__, original.__cause__),
            (description.__context__, original.__context__),
        ):
            if next_description is not None and next_original is not None:
                remaining.append((next_description, next_original))

        if isinstance(original, BaseExceptionGroup) and description.exceptions is not None:
            remaining.extend(zip(description.exceptions, original.exceptions, strict=True))


def _name_problems(error: ValidationError | ValidationException) -> str:
    if isinstance(error, ValidationError):
        problems: Sequence[Any] = error.errors(include_url=False, include_context=False, include_input=False)
    else:
        problems = error.errors()

    known_names = REQUEST_PARTS | _field_names()
    # Not `msg`: the text of a custom validator may repeat the value.
    places = [f"{_describe_place(problem, known_names)} ({problem['type']})" for problem in problems]

    return f"invalid values, left out here: {', '.join(places)}"


def _describe_place(problem: Any, known_names: set[str]) -> str:
    """The path to the value. A name that is not a field, such as the key of a dict, may be private."""
    place = [str(part) if isinstance(part, int) or part in known_names else HIDDEN for part in problem["loc"]]

    if problem["type"] == "extra_forbidden":
        place[-1] = HIDDEN

    return ".".join(place)


def _field_names() -> set[str]:
    """The names and aliases of the fields of every model in the app."""
    names: set[str] = set()
    seen: set[type[BaseModel]] = set()
    remaining = [BaseModel]

    while remaining:
        model = remaining.pop()

        if model in seen:
            continue

        seen.add(model)
        remaining.extend(model.__subclasses__())

        for name, field in model.model_fields.items():
            names.update(alias for alias in (name, field.alias) if alias is not None)

    return names
