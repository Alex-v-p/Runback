"""Default deny: `create_app` puts these two checks in front of every route that is not public."""

from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import APIKeyCookie

from runback.auth import service as auth_service
from runback.auth.models import AuthSession
from runback.core.db import DbSession
from runback.core.errors import Forbidden, NotSignedIn

SESSION_COOKIE = "runback_session"

# The web app reads this cookie and repeats its value in the header. Another site can make the
# browser send the cookies, but it can neither read them nor set the header.
CSRF_COOKIE = "runback_csrf"
CSRF_HEADER = "X-CSRF-Token"

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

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
