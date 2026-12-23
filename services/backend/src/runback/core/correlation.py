"""The id that ties a request, its activity events and its jobs together."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from uuid import UUID

_current: ContextVar[UUID | None] = ContextVar("runback_correlation_id", default=None)


def current_correlation_id() -> UUID | None:
    return _current.get()


@contextmanager
def correlation(correlation_id: UUID | None) -> Iterator[None]:
    token = _current.set(correlation_id)

    try:
        yield
    finally:
        _current.reset(token)
