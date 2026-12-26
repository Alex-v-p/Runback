"""Errors that are meant to reach the owner. The API turns them into `application/problem+json`."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

# As many as one change may touch.
MAX_IDS = 500


@dataclass(frozen=True)
class ExistingAnswer:
    """What stands there already, for a save that comes too late: the answer, the device and the time.

    Shown on screen like `detail`, so it follows the same rule.
    """

    label: str | None = None
    device: str | None = None
    answered_at: datetime | None = None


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
        ids: Sequence[UUID | str] = (),
        answered: ExistingAnswer | None = None,
        activity_event_id: UUID | None = None,
    ) -> None:
        """`ids`: what the refusal is about, such as the rows to untick. `answered`: what stands there
        already. `activity_event_id`: the line in the history about this failure, when one was recorded."""
        super().__init__(detail)

        self.detail = detail
        self.code = code or self.code
        self.title = title or self.title
        self.status = status or self.status
        self.headers = headers or {}
        self.ids = [str(item) for item in ids][:MAX_IDS]
        self.answered = answered
        self.activity_event_id = activity_event_id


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
