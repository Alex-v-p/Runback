"""Which browser a change comes from, and on which page the owner gave an answer: for the history."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class Browser:
    """A signed-in browser. `label` is a rough name such as "Firefox on Linux"."""

    label: str | None
    auth_session_id: UUID | None


_browser: ContextVar[Browser | None] = ContextVar("runback_browser", default=None)
_answers_in_check_up: ContextVar[bool] = ContextVar("runback_answers_in_check_up", default=False)


def current_browser() -> Browser | None:
    return _browser.get()


def answers_in_check_up() -> bool:
    return _answers_in_check_up.get()


@contextmanager
def acting_in(browser: Browser | None, *, in_check_up: bool = False) -> Iterator[None]:
    browser_token = _browser.set(browser)
    page_token = _answers_in_check_up.set(in_check_up)

    try:
        yield
    finally:
        _answers_in_check_up.reset(page_token)
        _browser.reset(browser_token)
