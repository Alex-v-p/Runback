"""Logging of the API and the worker: to standard error, where Docker collects it.

Never log a query string, search words, note text, credentials or cookies.
"""

import logging
import traceback
from collections.abc import Sequence
from types import TracebackType
from typing import Any

from fastapi.exceptions import ValidationException
from pydantic import ValidationError

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"

# Uvicorn also logs an exception that the API already logged, through a handler of its own.
SERVER_LOGGERS = ("uvicorn", "uvicorn.error")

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

        return _describe_with_causes(error).rstrip("\n") if error is not None else ""


def _describe_with_causes(error: BaseException) -> str:
    """Like `traceback.format_exception`, which has no way to replace the text of one exception."""
    parts = []

    if error.__cause__ is not None:
        parts.append(_describe_with_causes(error.__cause__))
        parts.append("\nThe above exception was the direct cause of the following exception:\n\n")
    elif error.__context__ is not None and not error.__suppress_context__:
        parts.append(_describe_with_causes(error.__context__))
        parts.append("\nDuring handling of the above exception, another exception occurred:\n\n")

    parts.append("Traceback (most recent call last):\n")
    parts.extend(traceback.format_tb(error.__traceback__))
    parts.append(f"{type(error).__module__}.{type(error).__qualname__}: {_safe_text(error)}\n")

    if isinstance(error, BaseExceptionGroup):
        for number, member in enumerate(error.exceptions, start=1):
            parts.append(f"\nException {number} of the group:\n\n{_describe_with_causes(member)}")

    return "".join(parts)


def _safe_text(error: BaseException) -> str:
    if isinstance(error, ValidationError):
        problems: Sequence[Any] = error.errors(include_url=False, include_context=False, include_input=False)
    elif isinstance(error, ValidationException):
        problems = error.errors()
    else:
        return str(error)

    # Not `msg`: the text of a custom validator may repeat the value.
    places = [f"{'.'.join(map(str, problem['loc']))} ({problem['type']})" for problem in problems]

    return f"invalid values, left out here: {', '.join(places)}"
