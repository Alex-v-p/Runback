"""Server-side sessions. Signing in, setup, rate limits and revocation arrive with the auth slice."""

import hashlib
import hmac
import secrets
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.auth.models import AuthSession
from runback.core import clock

TOKEN_BYTES = 32


@dataclass(frozen=True)
class IssuedSession:
    """The only moment the plain tokens exist on the server: hand them to the browser and forget them."""

    session: AuthSession
    token: str = field(repr=False)
    csrf_token: str = field(repr=False)


def start_session(db: Session, *, lifetime: timedelta, client_label: str | None = None) -> IssuedSession:
    token = secrets.token_urlsafe(TOKEN_BYTES)
    csrf_token = secrets.token_urlsafe(TOKEN_BYTES)
    now = clock.now()

    session = AuthSession(
        token_hash=hash_token(token),
        csrf_token_hash=hash_token(csrf_token),
        created_at=now,
        last_seen_at=now,
        expires_at=now + lifetime,
        client_label=client_label,
    )
    db.add(session)
    db.flush()

    return IssuedSession(session=session, token=token, csrf_token=csrf_token)


def find_active_session(db: Session, token: str) -> AuthSession | None:
    """The session of this token, unless it is unknown, expired or revoked."""
    return db.scalars(
        select(AuthSession).where(
            AuthSession.token_hash == hash_token(token),
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > clock.now(),
        )
    ).one_or_none()


def csrf_token_matches(session: AuthSession, csrf_token: str) -> bool:
    return hmac.compare_digest(session.csrf_token_hash, hash_token(csrf_token))


def hash_token(token: str) -> str:
    # A fast hash is enough here: the token is 256 random bits, not a password.
    return hashlib.sha256(token.encode("utf-8", "surrogateescape")).hexdigest()
