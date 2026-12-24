"""Slows down guessing of the password, the setup token and reset codes.

Every password try is stored as failed, in its own transaction, before the password is checked: parallel
tries cannot slip past the count, and a refused request does not roll the count back. The setup token and
reset codes are too long to guess, so they are checked first and only wrong ones are counted.

Each purpose has its own budget, so guessing at one never blocks another. Within a budget the limits
hold for as long as the guessing goes on, so somebody else can use up the tries for signing in from an
unknown browser. The owner still gets in from a browser that signed in before (`known_devices`) and
with a reset code, and can always do the first setup with the right token.
"""

import math
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import ColumnElement, delete, func, select, update
from sqlalchemy.orm import Session

from runback.activity import service as activity
from runback.auth.models import AttemptPurpose, LoginAttempt
from runback.core import clock
from runback.core.db import session_scope
from runback.core.errors import AppError

WINDOW = timedelta(minutes=15)
# Failures from one address since its last success.
CLIENT_LIMIT = 5

# Failures from all addresses together, because one guesser can use many addresses.
TOTAL_WINDOW = timedelta(minutes=5)
TOTAL_LIMIT = 20

# Secrets that are checked before their budget. Waiting does not help here, and a reset code would
# expire meanwhile, so the answer must not tell the owner to wait.
WRONG_SECRET_DETAILS: dict[AttemptPurpose, str] = {
    "setup": "That setup token is not right. Check it and enter it again; the right one works at once.",
    "password_reset": (
        "That code is not right or no longer valid. Check it and enter it again, or create a new one on the "
        "server; a right code works at once."
    ),
}

# What the history says once a purpose used up its budget.
SIGN_IN_BLOCKED = "Further sign-in tries were blocked for a while after too many wrong ones."
BLOCKED_SUMMARIES: dict[AttemptPurpose, str] = {
    "setup": "Many wrong setup tokens were refused.",
    "sign_in": SIGN_IN_BLOCKED,
    "known_device": SIGN_IN_BLOCKED,
    "password_change": (
        "Further tries to change the password were blocked for a while after too many wrong passwords."
    ),
    "password_reset": "Many wrong reset codes were refused.",
}


class TooManyAttempts(AppError):
    status = 429
    code = "too_many_attempts"
    title = "Too many tries"


def begin_attempt(purpose: AttemptPurpose, client_key: str) -> UUID:
    """Counts one try, or raises `TooManyAttempts`. Call `attempt_succeeded` when the secret was right."""
    with session_scope() as db:
        # Held until the commit, so two requests cannot both take the last free try.
        db.execute(select(func.pg_advisory_xact_lock(func.hashtext("runback.auth.attempts"))))

        now = clock.now()
        db.execute(delete(LoginAttempt).where(LoginAttempt.attempted_at <= now - WINDOW))

        wait = _waiting_time(db, purpose, client_key, now)

        if wait is None:
            attempt = LoginAttempt(purpose=purpose, client_key=client_key, attempted_at=now, succeeded=False)
            db.add(attempt)
            db.flush()

            return attempt.id

        _record_blocked(db, purpose, now)

    # No time to wait is named for these: the right secret works at once, and the form must stay usable.
    if purpose in WRONG_SECRET_DETAILS:
        raise TooManyAttempts(WRONG_SECRET_DETAILS[purpose])

    seconds = math.ceil(wait.total_seconds())
    minutes = math.ceil(seconds / 60)

    raise TooManyAttempts(
        f"Try again in {minutes} minute{'' if minutes == 1 else 's'}.",
        headers={"Retry-After": str(seconds)},
    )


def pause_seconds(db: Session, purpose: AttemptPurpose, client_key: str) -> int | None:
    """How long this client has to wait before its next try, without counting one."""
    wait = _waiting_time(db, purpose, client_key, clock.now())

    return None if wait is None else math.ceil(wait.total_seconds())


def attempt_succeeded(db: Session, attempt_id: UUID) -> None:
    db.execute(update(LoginAttempt).where(LoginAttempt.id == attempt_id).values(succeeded=True))


def clear_attempts(db: Session) -> None:
    db.execute(delete(LoginAttempt))


def _waiting_time(db: Session, purpose: AttemptPurpose, client_key: str, now: datetime) -> timedelta | None:
    same_purpose = LoginAttempt.purpose == purpose
    last_success = db.scalar(
        select(func.max(LoginAttempt.attempted_at)).where(
            same_purpose, LoginAttempt.client_key == client_key, LoginAttempt.succeeded
        )
    )
    own_failures = [same_purpose, LoginAttempt.client_key == client_key]

    if last_success is not None:
        own_failures.append(LoginAttempt.attempted_at > last_success)

    waits = [
        _wait_for(db, now, CLIENT_LIMIT, WINDOW, *own_failures),
        _wait_for(db, now, TOTAL_LIMIT, TOTAL_WINDOW, same_purpose),
    ]

    return max((wait for wait in waits if wait is not None), default=None)


def _wait_for(
    db: Session, now: datetime, limit: int, window: timedelta, *conditions: ColumnElement[bool]
) -> timedelta | None:
    """How long until fewer than `limit` of these failures are inside the window."""
    # The newest failure that has to age out, if there are `limit` or more.
    blocking = db.scalar(
        select(LoginAttempt.attempted_at)
        .where(~LoginAttempt.succeeded, LoginAttempt.attempted_at > now - window, *conditions)
        .order_by(LoginAttempt.attempted_at.desc())
        .offset(limit - 1)
        .limit(1)
    )

    return None if blocking is None else blocking + window - now


def _record_blocked(db: Session, purpose: AttemptPurpose, now: datetime) -> None:
    # One event per purpose and window: a flood of refused requests must not flood the history.
    window_number = int(now.timestamp() // TOTAL_WINDOW.total_seconds())

    activity.record(
        db,
        actor=activity.APP,
        action="auth.attempts_blocked",
        target_type="account",
        # The pause itself worked. "rejected" is only the owner's no.
        outcome="succeeded",
        summary=BLOCKED_SUMMARIES[purpose],
        facts={"purpose": purpose},
        source="api",
        # The purpose comes last: "password_reset:" and a value would look like a password in a key.
        idempotency_key=f"auth.attempts_blocked:{window_number}:{purpose}",
    )
