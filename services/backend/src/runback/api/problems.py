"""Errors as `application/problem+json`, and the correlation id and log line every request gets."""

import logging
import time
from dataclasses import asdict
from datetime import datetime
from http import HTTPStatus
from typing import Any
from uuid import UUID

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from runback.core.correlation import correlation
from runback.core.errors import AppError
from runback.core.ids import new_id

logger = logging.getLogger(__name__)

PROBLEM_MEDIA_TYPE = "application/problem+json"
CORRELATION_HEADER = "X-Correlation-ID"


class AnsweredAlready(BaseModel):
    """What stands there already, when a save came too late."""

    label: str | None
    device: str | None
    answered_at: datetime | None


class Problem(BaseModel):
    """What every failed request returns. `code` is stable; `detail` is written for the owner."""

    type: str = "about:blank"
    title: str
    status: int
    code: str
    detail: str
    correlation_id: UUID | None
    # The three below are left out when there is nothing to say.
    ids: list[str] | None = None
    answered: AnsweredAlready | None = None
    activity_event_id: UUID | None = None


class ProblemResponse(JSONResponse):
    media_type = PROBLEM_MEDIA_TYPE


class CorrelationMiddleware:
    """Gives each request an id of our own making; one sent by the client is not trusted.

    Also logs the request, instead of Uvicorn: its access log shows the query string, which holds
    the owner's search words.
    """

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        correlation_id = new_id()
        scope.setdefault("state", {})["correlation_id"] = correlation_id
        started = time.monotonic()
        # What the client gets when the app raises before it answers.
        status = 500

        async def send_with_id(message: Message) -> None:
            nonlocal status

            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)[CORRELATION_HEADER] = str(correlation_id)

            await send(message)

        try:
            with correlation(correlation_id):
                await self._app(scope, receive, send_with_id)
        finally:
            duration_ms = round((time.monotonic() - started) * 1000)
            # %r: a path may hold a line break, which would fake a second log line.
            logger.info(
                "%s %r %d %d ms %s", scope["method"], scope["path"], status, duration_ms, correlation_id
            )


def install_problem_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _handle_app_error)
    app.add_exception_handler(HTTPException, _handle_http_exception)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(Exception, _handle_unexpected_error)


def app_error_response(request: Request, error: AppError) -> ProblemResponse:
    return _problem(
        request,
        status=error.status,
        code=error.code,
        title=error.title,
        detail=error.detail,
        headers=error.headers,
        ids=error.ids or None,
        answered=None if error.answered is None else AnsweredAlready(**asdict(error.answered)),
        activity_event_id=error.activity_event_id,
    )


def _handle_app_error(request: Request, error: Exception) -> ProblemResponse:
    assert isinstance(error, AppError)

    return app_error_response(request, error)


def _handle_http_exception(request: Request, error: Exception) -> ProblemResponse:
    """Errors raised by the framework itself, such as an unknown address or a wrong method."""
    assert isinstance(error, HTTPException)
    status = HTTPStatus(error.status_code)

    return _problem(
        request,
        status=status.value,
        code=status.name.lower(),
        title=status.phrase,
        detail=f"The server answered: {status.phrase.lower()}.",
        headers=dict(error.headers or {}),
    )


def _handle_validation_error(request: Request, error: Exception) -> ProblemResponse:
    assert isinstance(error, RequestValidationError)

    # Names the fields only: the rejected values may be private, a password for example.
    fields = {".".join(str(part) for part in item["loc"][1:]) or "request" for item in error.errors()}

    return _problem(
        request,
        status=422,
        code="validation_failed",
        title="Some input is not valid",
        detail=f"Check this input: {', '.join(sorted(fields))}.",
    )


def _handle_unexpected_error(request: Request, error: Exception) -> ProblemResponse:
    logger.error("Request %s failed unexpectedly", _correlation_id(request), exc_info=error)

    return _problem(
        request,
        status=500,
        code="internal_error",
        title="Something went wrong",
        detail="The app ran into an unexpected problem. The log has the details.",
    )


def _problem(
    request: Request,
    *,
    status: int,
    code: str,
    title: str,
    detail: str,
    headers: dict[str, str] | None = None,
    ids: list[str] | None = None,
    answered: AnsweredAlready | None = None,
    activity_event_id: UUID | None = None,
) -> ProblemResponse:
    problem = Problem(
        title=title,
        status=status,
        code=code,
        detail=detail,
        correlation_id=_correlation_id(request),
        ids=ids,
        answered=answered,
        activity_event_id=activity_event_id,
    )
    absent = {name for name in ("ids", "answered", "activity_event_id") if getattr(problem, name) is None}
    content: dict[str, Any] = problem.model_dump(mode="json", exclude=absent)

    return ProblemResponse(content, status_code=status, headers=headers)


def _correlation_id(request: Request) -> UUID | None:
    return getattr(request.state, "correlation_id", None)
