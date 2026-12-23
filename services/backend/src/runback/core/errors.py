"""Errors that are meant to reach the owner. The API turns them into `application/problem+json`."""


class AppError(Exception):
    """An expected failure with a stable `code` and an English sentence for the owner.

    `detail` is shown on screen: never put a credential, a host path or a stack trace in it.
    """

    status = 500
    code = "internal_error"
    title = "Something went wrong"

    def __init__(
        self,
        detail: str,
        *,
        code: str | None = None,
        title: str | None = None,
        status: int | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(detail)

        self.detail = detail
        self.code = code or self.code
        self.title = title or self.title
        self.status = status or self.status
        self.headers = headers or {}


class InvalidRequest(AppError):
    status = 400
    code = "invalid_request"
    title = "This request is not valid"


class NotSignedIn(AppError):
    status = 401
    code = "not_signed_in"
    title = "Sign in first"


class Forbidden(AppError):
    status = 403
    code = "forbidden"
    title = "This is not allowed"


class NotFound(AppError):
    status = 404
    code = "not_found"
    title = "Not found"


class Conflict(AppError):
    status = 409
    code = "conflict"
    title = "This does not fit the current state"


class Unavailable(AppError):
    status = 503
    code = "unavailable"
    title = "Not available right now"


class StartupRefused(Exception):
    """The process must not start: serving with this configuration could damage or mix data."""
