"""Keeps the answer to a change that worked, so that the same request sent again is not done twice.

A browser gives every change a random number and sends it with each try (D44). The number is claimed
before the work starts and the answer is kept for 15 minutes. A request that failed or was refused
leaves nothing, so its number may run again.

The transaction that saves the change also marks the row (`finished_at` on a row that is still
`running`). So after any fault it is known whether the change was made: a marked row is never run again,
and an unmarked one of a request that is not running any more was never saved.

What a stored row may hold: the answer of a route, or the id of a sign-in. Never a password, code,
cookie or key: of the request there is only a keyed hash.
"""

import hashlib
import hmac
import secrets
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import timedelta
from typing import Literal
from uuid import UUID

from sqlalchemy import and_, delete, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from runback.core import clock
from runback.core.db import Json, change_hooks, session_scope
from runback.core.models import RequestResult

KEPT_FOR = timedelta(minutes=15)
# Rows that never got an answer. Long after anybody would send the request again.
ABANDONED_AFTER = timedelta(days=1)

# How long to wait for a first try whose transaction is just being saved.
LOCK_WAIT = "1s"
LOCK_NOT_AVAILABLE = "55P03"

# The key lives only in this process, never in the database: a copy of the database cannot be used to
# guess the passwords that were in a request. The API runs as one process.
_KEY = secrets.token_bytes(32)
_KEY_ID = secrets.token_hex(4)

# What this process is running now. The API is one process, so a `running` row that is not in here
# belongs to a request that has ended.
_running: set[UUID] = set()
_running_lock = threading.Lock()

# Answers of changes that were saved while the row could not be written.
_not_stored: dict[UUID, tuple[int, Json]] = {}

_current: ContextVar[UUID | None] = ContextVar("runback_request_number", default=None)

Outcome = Literal["claimed", "done", "saved", "running", "other_request", "unknown"]


@dataclass(frozen=True)
class Claim:
    """`claimed`: run it now. `done`: here is the answer. `saved`: the change was made, but its answer is
    lost. `running`: ask again shortly.

    `other_request`: the number belongs to another session, route or contents. `unknown`: it was answered
    before the server restarted, so its contents cannot be compared.
    """

    outcome: Outcome
    status_code: int | None = None
    answer: Json | None = None


def fingerprint(*, session_id: UUID | None, route: str, query: bytes, body: bytes) -> str:
    """Ties a number to who sent it and what it asked."""
    mac = hmac.new(_KEY, digestmod=hashlib.sha256)

    # Each part with its length, so that no two requests run together into the same input.
    for part in (str(session_id).encode(), route.encode(), query, body):
        mac.update(len(part).to_bytes(8))
        mac.update(part)

    return f"{_KEY_ID}:{mac.hexdigest()}"


def reserve(number: UUID) -> bool:
    """False while this process works on the number already. Call `release` when done."""
    with _running_lock:
        if number in _running:
            return False

        _running.add(number)

        return True


def release(number: UUID) -> None:
    with _running_lock:
        _running.discard(number)


@contextmanager
def running(number: UUID) -> Iterator[None]:
    """The changes saved inside this block are those of this number."""
    token = _current.set(number)

    try:
        yield
    finally:
        _current.reset(token)


def claim(number: UUID, route: str, body_hash: str) -> Claim:
    """Only for a number that the caller reserved."""
    try:
        return _claim(number, route, body_hash)
    except OperationalError as error:
        if getattr(error.orig, "sqlstate", None) != LOCK_NOT_AVAILABLE:
            raise

        # The transaction of a first try still holds the row.
        return Claim("running")


def _claim(number: UUID, route: str, body_hash: str) -> Claim:
    with session_scope() as db:
        now = clock.now()
        db.execute(text(f"SET LOCAL lock_timeout = '{LOCK_WAIT}'"))
        db.execute(
            delete(RequestResult).where(
                or_(
                    and_(RequestResult.state == "done", RequestResult.finished_at <= now - KEPT_FOR),
                    RequestResult.created_at <= now - ABANDONED_AFTER,
                )
            )
        )

        # Of two requests with one number at once, the second waits here for the first to commit.
        claimed = db.execute(
            insert(RequestResult)
            .values(id=number, route=route, body_hash=body_hash, state="running", created_at=now)
            .on_conflict_do_nothing()
            .returning(RequestResult.id)
        ).one_or_none()

        if claimed is not None:
            return Claim("claimed")

        # Locked: a first try whose connection broke may still be committing, and then this waits to
        # see its mark.
        stored = db.scalars(
            select(RequestResult).where(RequestResult.id == number).with_for_update()
        ).one_or_none()

        # Removed between the two statements: the first try failed just now.
        if stored is None:
            return Claim("running")

        if stored.route != route:
            return Claim("other_request")

        # Never saved, and not running any more: it starts over, with other contents too. Nothing was
        # done with the first ones, so there is nothing to tell apart (a setup or reset that broke off).
        if stored.state == "running" and stored.finished_at is None:
            stored.body_hash = body_hash
            stored.created_at = now

            return Claim("claimed")

        before_restart = stored.body_hash.partition(":")[0] != _KEY_ID

        if not (before_restart or hmac.compare_digest(stored.body_hash, body_hash)):
            return Claim("other_request")

        if stored.state == "done":
            if before_restart:
                return Claim("unknown")

            return Claim("done", status_code=stored.status_code, answer=stored.answer)

        if before_restart or number not in _not_stored:
            return Claim("saved")

        status_code, answer = _not_stored.pop(number)
        stored.state = "done"
        stored.status_code = status_code
        stored.answer = answer

        return Claim("done", status_code=status_code, answer=answer)


def finish(number: UUID, *, status_code: int, answer: Json) -> None:
    with session_scope() as db:
        db.execute(
            update(RequestResult)
            .where(RequestResult.id == number)
            .values(state="done", status_code=status_code, answer=answer, finished_at=clock.now())
        )


def keep_for_later(number: UUID, *, status_code: int, answer: Json) -> None:
    """For when `finish` failed: the next repeat stores it."""
    _not_stored[number] = (status_code, answer)


def replace_answer(number: UUID, answer: Json) -> None:
    """Without keeping the row any longer."""
    with session_scope() as db:
        db.execute(update(RequestResult).where(RequestResult.id == number).values(answer=answer))


def forget(number: UUID) -> None:
    """For a request that did not work: the same number may run again. A row whose change was saved
    stays, whatever the request answered."""
    with session_scope() as db:
        db.execute(
            delete(RequestResult).where(RequestResult.id == number, RequestResult.finished_at.is_(None))
        )


def _mark_saved(db: Session) -> None:
    number = _current.get()

    if number is not None:
        db.execute(update(RequestResult).where(RequestResult.id == number).values(finished_at=clock.now()))


change_hooks.append(_mark_saved)
