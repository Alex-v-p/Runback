"""Keeps the answer to a change that worked, so that the same request sent again is not done twice.

A browser gives every change a random number and sends it with each try (D44). The number is claimed
before the work starts and the answer is kept for 15 minutes. A request that failed or was refused
leaves nothing, so its number may run again.

What a stored row may hold: the answer of a route, or the id of a sign-in. Never a password, code,
cookie or key: of the request there is only a keyed hash.
"""

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import timedelta
from typing import Literal
from uuid import UUID

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from runback.core import clock
from runback.core.db import Json, session_scope
from runback.core.models import RequestResult

KEPT_FOR = timedelta(minutes=15)
# A request that never ended: its process stopped. Its number stays taken until then, because nobody
# knows whether the change was made.
ABANDONED_AFTER = timedelta(days=1)

# The key lives only in this process, never in the database: a copy of the database cannot be used to
# guess the passwords that were in a request. The API runs as one process.
_KEY = secrets.token_bytes(32)
_KEY_ID = secrets.token_hex(4)

Outcome = Literal["claimed", "done", "running", "other_request", "unknown"]


@dataclass(frozen=True)
class Claim:
    """`claimed`: run it now. `done`: here is the answer. `running`: ask again shortly.

    `other_request`: the number belongs to another session, route or contents. `unknown`: it was used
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


def claim(number: UUID, route: str, body_hash: str) -> Claim:
    with session_scope() as db:
        now = clock.now()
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

        stored = db.scalars(select(RequestResult).where(RequestResult.id == number)).one_or_none()

        # Removed between the two statements: the first try failed just now.
        if stored is None:
            return Claim("running")

        if stored.body_hash.partition(":")[0] != _KEY_ID:
            return Claim("unknown")

        if stored.route != route or not hmac.compare_digest(stored.body_hash, body_hash):
            return Claim("other_request")

        if stored.state == "running":
            return Claim("running")

        return Claim("done", status_code=stored.status_code, answer=stored.answer)


def finish(number: UUID, *, status_code: int, answer: Json) -> None:
    with session_scope() as db:
        db.execute(
            update(RequestResult)
            .where(RequestResult.id == number)
            .values(state="done", status_code=status_code, answer=answer, finished_at=clock.now())
        )


def forget(number: UUID) -> None:
    """For a request that did not work: the same number may run again."""
    with session_scope() as db:
        db.execute(delete(RequestResult).where(RequestResult.id == number))
