"""Remembers browsers in which the owner signed in before.

Such a browser has its own budget of sign-in tries, so that somebody else's guessing cannot keep the
owner out of it. It still needs the password: a stolen device token only buys a few guesses.
"""

import hashlib
import secrets
from datetime import timedelta
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from runback.auth.models import KnownDevice
from runback.core import clock

# Since the last sign-in. Longer than any session, or it would be gone when it is needed.
LIFETIME = timedelta(days=365)

TOKEN_BYTES = 32


def find(db: Session, token: str) -> UUID | None:
    return db.scalar(
        select(KnownDevice.id).where(
            KnownDevice.token_hash == _hash(token),
            KnownDevice.last_signed_in_at > clock.now() - LIFETIME,
        )
    )


def remember(db: Session, token: str | None) -> str:
    """Call only after the owner proved who they are. Returns the token that the browser has to keep."""
    now = clock.now()
    db.execute(delete(KnownDevice).where(KnownDevice.last_signed_in_at <= now - LIFETIME))

    device_id = find(db, token) if token else None

    if token is not None and device_id is not None:
        db.execute(update(KnownDevice).where(KnownDevice.id == device_id).values(last_signed_in_at=now))

        return token

    new_token = secrets.token_urlsafe(TOKEN_BYTES)
    db.add(KnownDevice(token_hash=_hash(new_token), last_signed_in_at=now))

    return new_token


def _hash(token: str) -> str:
    # A fast hash is enough: the token is 256 random bits. A cookie can hold any characters.
    return hashlib.sha256(token.encode("utf-8", "surrogatepass")).hexdigest()
