"""Default deny: `create_app` puts these two checks in front of every route that is not public."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.security import APIKeyCookie
from sqlalchemy.exc import SQLAlchemyError
from starlette.types import ASGIApp, Receive, Scope, Send

from runback.api.problems import app_error_response, database_error_response
from runback.auth import service as auth_service
from runback.auth.models import AuthSession
from runback.core.browser import Browser, acting_in
from runback.core.db import DbSession, session_scope
from runback.core.errors import AppError, Forbidden, NotSignedIn

SESSION_COOKIE = "runback_session"

# The web app reads this cookie and repeats its value in the header. Another site can make the
# browser send the cookies, but it can neither read them nor set the header.
CSRF_COOKIE = "runback_csrf"
CSRF_HEADER = "X-CSRF-Token"

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

# The page that an answer comes from. The same calls serve several pages, and history keeps where an answer
# was given. Not part of the contract of a route: it changes nothing else, and an unknown page is ignored.
PAGE_HEADER = "X-Answered-From"
CHECK_UP_PAGE = "check-up"

session_cookie = APIKeyCookie(
    name=SESSION_COOKIE, scheme_name="session", description="Set by signing in.", auto_error=False
)


def require_session(db: DbSession, token: Annotated[str | None, Depends(session_cookie)]) -> AuthSession:
    session = auth_service.find_active_session(db, token) if token else None

    if session is None:
        raise NotSignedIn("Your session has ended or you are not signed in.")

    return session


# For routes that need to know which session is calling.
CurrentSession = Annotated[AuthSession, Depends(require_session)]


def require_csrf_token(request: Request, session: CurrentSession) -> None:
    if request.method in SAFE_METHODS:
        return

    csrf_token = request.headers.get(CSRF_HEADER)

    if csrf_token is None or not auth_service.csrf_token_matches(session, csrf_token):
        raise Forbidden(
            "Reload the page and try again.", code="csrf_failed", title="This page is out of date"
        )


SESSION_REQUIRED = [Depends(require_session), Depends(require_csrf_token)]


@dataclass(frozen=True)
class PublicRoute:
    methods: frozenset[str]
    pattern: re.Pattern[str]


class SessionBeforeBodyMiddleware:
    """Refuses a change without a session before its body is read.

    FastAPI reads and parses the body before it runs the dependencies above. On their own they would
    let anyone send a body, and answer a malformed one with a 422 instead of a 401.

    The change then runs with the browser it comes from, for the history.
    """

    def __init__(self, app: ASGIApp, public_routes: Sequence[PublicRoute]) -> None:
        self._app = app
        self._public_routes = public_routes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] not in SAFE_METHODS and not self._is_public(scope):
            request = Request(scope)

            try:
                session = await run_in_threadpool(_require_signed_in_change, request)
            except AppError as error:
                await app_error_response(request, error)(scope, receive, send)
                return
            except SQLAlchemyError as error:
                await database_error_response(request, error)(scope, receive, send)
                return

            # For the request numbers, which are kept per session.
            scope.setdefault("state", {})["auth_session_id"] = session.id

            browser = Browser(session.client_label, session.id)

            with acting_in(browser, in_check_up=request.headers.get(PAGE_HEADER) == CHECK_UP_PAGE):
                await self._app(scope, receive, send)

            return

        await self._app(scope, receive, send)

    def _is_public(self, scope: Scope) -> bool:
        return any(
            scope["method"] in route.methods and route.pattern.match(scope["path"])
            for route in self._public_routes
        )


def _require_signed_in_change(request: Request) -> AuthSession:
    with session_scope() as db:
        session = require_session(db, request.cookies.get(SESSION_COOKIE))
        require_csrf_token(request, session)

        return session
