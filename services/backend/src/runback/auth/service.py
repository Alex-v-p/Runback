"""The single account and its server-side sessions: setup, sign-in, sign-out and password changes."""

import hashlib
import hmac
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import ColumnElement, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from runback.activity import service as activity
from runback.auth import known_devices, limits, passwords
from runback.auth.models import OWNER_ID, AuthSession, EndReason, Owner
from runback.core import clock
from runback.core.browser import Browser, current_browser
from runback.core.config import get_settings
from runback.core.db import Json, session_scope
from runback.core.errors import AppError, Conflict, Forbidden, InvalidRequest, NotFound
from runback.core.models import AppSetting

TOKEN_BYTES = 32

# How stale `last_seen_at` may get, so that media range requests do not each write a row.
SEEN_INTERVAL = timedelta(minutes=5)

# The value in `.env.example`, which anyone can read.
PLACEHOLDER_SETUP_TOKEN = "demo-placeholder-setup-token"

# Outside demo mode. A right token works whatever the limits say, so its length has to stop guessing.
MIN_SETUP_TOKEN_LENGTH = 20

RESET_CODE_KEY = "password_reset_code"
RESET_CODE_LIFETIME = timedelta(minutes=15)
# No 0, 1, I or O: the owner copies the code by hand.
RESET_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
RESET_CODE_LENGTH = 16


class SignInFailed(AppError):
    status = 401
    code = "sign_in_failed"
    title = "Sign-in did not work"


@dataclass(frozen=True)
class IssuedSession:
    """The only moment the plain tokens exist on the server: hand them to the browser and forget them."""

    session: AuthSession
    token: str = field(repr=False)
    csrf_token: str = field(repr=False)


@dataclass(frozen=True)
class SignedIn:
    """What a browser gets when its owner signs in."""

    issued: IssuedSession
    device_token: str = field(repr=False)


# ---------------------------------------------------------------- sessions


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
    """The session of this token, unless it is unknown, expired or revoked. Using it keeps it alive."""
    session = db.scalars(
        select(AuthSession).where(AuthSession.token_hash == hash_token(token), *_still_active())
    ).one_or_none()

    if session is not None and clock.now() - session.last_seen_at >= SEEN_INTERVAL:
        _mark_seen(db, session)

    return session


def list_sessions(db: Session) -> list[AuthSession]:
    statement = select(AuthSession).where(*_still_active()).order_by(AuthSession.last_seen_at.desc())

    return list(db.scalars(statement))


def sign_out(db: Session, session: AuthSession) -> None:
    session.revoked_at = clock.now()
    session.end_reason = "sign_out"

    _record(db, "auth.sign_out", "Signed out.", session=session)


def end_session(db: Session, session_id: UUID) -> None:
    session = db.scalars(
        select(AuthSession).where(AuthSession.id == session_id, *_still_active())
    ).one_or_none()

    if session is None:
        raise NotFound("That device is already signed out.")

    session.revoked_at = clock.now()
    session.end_reason = "other_device"

    _record(
        db, "auth.session_ended", "Signed out a device.", facts={"signed_out": [_device_of_then(session)]}
    )


def csrf_token_matches(session: AuthSession, csrf_token: str) -> bool:
    return hmac.compare_digest(session.csrf_token_hash, hash_token(csrf_token))


def hash_token(token: str) -> str:
    # A fast hash is enough here: the token is 256 random bits, not a password.
    # surrogatepass: typed secrets can hold half a character, which must not end in a server error.
    return hashlib.sha256(token.encode("utf-8", "surrogatepass")).hexdigest()


def _still_active() -> tuple[ColumnElement[bool], ...]:
    now = clock.now()
    oldest_allowed = now - timedelta(days=get_settings().session_max_days)

    return (
        AuthSession.revoked_at.is_(None),
        AuthSession.expires_at > now,
        AuthSession.created_at > oldest_allowed,
    )


def _mark_seen(db: Session, session: AuthSession) -> None:
    now = clock.now()
    settings = get_settings()
    expires_at = min(
        now + timedelta(days=settings.session_idle_days),
        session.created_at + timedelta(days=settings.session_max_days),
    )

    # SKIP LOCKED: parallel requests of one browser must not wait for each other to write this.
    free_row = select(AuthSession.id).where(AuthSession.id == session.id).with_for_update(skip_locked=True)

    db.execute(
        update(AuthSession)
        .where(AuthSession.id.in_(free_row))
        .values(last_seen_at=now, expires_at=expires_at)
    )


def _sign_in_browser(db: Session, client_label: str | None, device_token: str | None) -> SignedIn:
    settings = get_settings()
    days = min(settings.session_idle_days, settings.session_max_days)

    return SignedIn(
        issued=start_session(db, lifetime=timedelta(days=days), client_label=client_label),
        device_token=known_devices.remember(db, device_token),
    )


def _end_all_sessions(db: Session, reason: EndReason) -> list[AuthSession]:
    """Returns those that were still signed in."""
    active = list_sessions(db)
    db.execute(
        update(AuthSession)
        .where(AuthSession.revoked_at.is_(None))
        .values(revoked_at=clock.now(), end_reason=reason)
    )

    return active


def _device_of_then(session: AuthSession) -> Json:
    return {"id": str(session.id), "name": session.client_label}


# ---------------------------------------------------------------- first setup


def is_set_up(db: Session) -> bool:
    return db.scalar(select(Owner.id)) is not None


def setup_problem() -> str | None:
    """Why the deployment's settings do not allow a first setup, in words for the owner."""
    settings = get_settings()
    # Spaces alone are no secret, and spaces around the example value do not make it one.
    token = settings.setup_token.get_secret_value().strip() if settings.setup_token else ""

    if token == "":
        return "Set RUNBACK_SETUP_TOKEN to a long random value on the server, then restart Runback."

    if settings.mode == "demo":
        return None

    if token == PLACEHOLDER_SETUP_TOKEN:
        return (
            "RUNBACK_SETUP_TOKEN still holds the example value. Set a long random value on the server, "
            "then restart Runback."
        )

    if len(token) < MIN_SETUP_TOKEN_LENGTH:
        return (
            f"RUNBACK_SETUP_TOKEN is too short. Set a random value of at least {MIN_SETUP_TOKEN_LENGTH} "
            "characters on the server, then restart Runback."
        )

    return None


def set_up(
    *,
    setup_token: str,
    password: str,
    client_key: str,
    client_label: str | None,
    device_token: str | None = None,
) -> SignedIn:
    """Creates the owner and signs them in. Manages its own transactions, like `sign_in`."""
    with session_scope() as db:
        if is_set_up(db):
            raise _already_set_up()

    problem = setup_problem()

    if problem is not None:
        raise Forbidden(problem, code="setup_unavailable")

    passwords.require_acceptable(password)
    expected = get_settings().setup_token

    # Only wrong tokens count. Before setup there is no known browser and no reset code, so somebody
    # else's guessing could otherwise keep the owner out.
    if expected is None or not _same_secret(setup_token, expected.get_secret_value()):
        limits.begin_attempt("setup", client_key)
        _record_refusal(
            "auth.setup", "A first setup with a wrong setup token was refused.", client_label=client_label
        )

        raise Forbidden("That setup token is not right.", code="wrong_setup_token")

    password_hash = passwords.hash_password(password)

    with session_scope() as db:
        # Of two setups at the same moment, the second waits here and then inserts nothing.
        created = db.execute(
            insert(Owner)
            .values(id=OWNER_ID, password_hash=password_hash)
            .on_conflict_do_nothing()
            .returning(Owner.id)
        ).one_or_none()

        if created is None:
            raise _already_set_up()

        signed_in = _sign_in_browser(db, client_label, device_token)
        _record(db, "auth.setup", "Set up Runback and chose a password.", session=signed_in.issued.session)

        return signed_in


def _already_set_up() -> Conflict:
    return Conflict("Runback is already set up. Sign in instead.", code="already_set_up")


# ---------------------------------------------------------------- sign-in


def sign_in(
    *, password: str, client_key: str, client_label: str | None, device_token: str | None = None
) -> SignedIn:
    with session_scope() as db:
        password_hash = db.scalar(select(Owner.password_hash))
        device_id = known_devices.find(db, device_token) if device_token else None

    if device_id is None:
        attempt_id = limits.begin_attempt("sign_in", client_key)
    else:
        # Its own budget: guessing from elsewhere, also behind the same address, cannot use it up.
        attempt_id = limits.begin_attempt("known_device", str(device_id))

    # Without an account the answer is the same as for a wrong password.
    if password_hash is not None and passwords.password_matches(password_hash, password):
        with session_scope() as db:
            # The password may have been changed while this one was being checked.
            current_hash = db.scalar(select(Owner.password_hash).with_for_update(read=True))

            if current_hash == password_hash:
                limits.attempt_succeeded(db, attempt_id)
                signed_in = _sign_in_browser(db, client_label, device_token)
                _record(db, "auth.sign_in", "Signed in.", session=signed_in.issued.session)

                return signed_in

    _record_refusal("auth.sign_in", "A sign-in with a wrong password was refused.", client_label=client_label)

    raise SignInFailed("That password is not right.")


# ---------------------------------------------------------------- password


def change_password(db: Session, *, current_password: str, new_password: str, client_key: str) -> None:
    """Ends every session, the caller's included."""
    passwords.require_acceptable(new_password)

    # A stolen session must not allow unlimited guessing of the password.
    attempt_id = limits.begin_attempt("password_change", client_key)
    owner = db.get_one(Owner, OWNER_ID, with_for_update=True)

    if not passwords.password_matches(owner.password_hash, current_password):
        _record_refusal("auth.password_changed", "A password change with a wrong password was refused.")

        # Not a 401: the session is still good.
        raise InvalidRequest("Your current password is not right.", code="wrong_password")

    limits.attempt_succeeded(db, attempt_id)
    ended = _replace_password(db, owner, new_password, "password_changed")
    _record(
        db,
        "auth.password_changed",
        "Changed the password and signed out all devices.",
        facts={"signed_out": [_device_of_then(session) for session in ended]},
    )


def create_reset_code(db: Session) -> str:
    """For the command on the server. Replaces an earlier code and lifts a block on guessing."""
    code = "".join(secrets.choice(RESET_CODE_ALPHABET) for _ in range(RESET_CODE_LENGTH))
    value = {
        "code_hash": hash_token(code),
        "expires_at": (clock.now() + RESET_CODE_LIFETIME).isoformat(),
    }

    db.execute(
        insert(AppSetting)
        .values(key=RESET_CODE_KEY, value=value)
        .on_conflict_do_update(index_elements=[AppSetting.key], set_={"value": value})
    )
    limits.clear_attempts(db)
    _record(db, "auth.reset_code_created", "Created a password reset code on the server.", source="command")

    return "-".join(code[start : start + 4] for start in range(0, len(code), 4))


def reset_password(
    *,
    code: str,
    new_password: str,
    client_key: str,
    client_label: str | None,
    device_token: str | None = None,
) -> SignedIn:
    """Ends every session and signs in the browser that sent the code, which needs no free try for it."""
    # First, so that a password that is too short does not use up the code.
    passwords.require_acceptable(new_password)

    # A right code works whatever the limits say, or somebody else's guessing could keep the owner out.
    # That gives a guesser nothing: a code has 80 random bits and lives for minutes.
    with session_scope() as db:
        # Locked, so that one code cannot be used twice at the same moment.
        stored = db.get(AppSetting, RESET_CODE_KEY, with_for_update=True)
        typed = "".join(character for character in code.upper() if character.isalnum())

        if (
            stored is not None
            and hmac.compare_digest(stored.value["code_hash"], hash_token(typed))
            and datetime.fromisoformat(stored.value["expires_at"]) > clock.now()
        ):
            db.delete(stored)
            owner = db.get_one(Owner, OWNER_ID, with_for_update=True)
            ended = _replace_password(db, owner, new_password, "password_reset")
            signed_in = _sign_in_browser(db, client_label, device_token)
            _record(
                db,
                "auth.password_reset",
                "Reset the password and signed out all devices.",
                session=signed_in.issued.session,
                facts={"signed_out": [_device_of_then(session) for session in ended]},
            )

            return signed_in

    limits.begin_attempt("password_reset", client_key)

    _record_refusal(
        "auth.password_reset",
        "A password reset with a wrong or old code was refused.",
        client_label=client_label,
    )

    raise InvalidRequest(
        "That code is not right or no longer valid. Create a new one on the server.", code="wrong_reset_code"
    )


def _replace_password(db: Session, owner: Owner, new_password: str, reason: EndReason) -> list[AuthSession]:
    """Returns the sign-ins that this ended."""
    owner.password_hash = passwords.hash_password(new_password)
    owner.password_changed_at = clock.now()

    ended = _end_all_sessions(db, reason)

    # A code asked for before this change must not undo it.
    stored = db.get(AppSetting, RESET_CODE_KEY)

    if stored is not None:
        db.delete(stored)

    return ended


# ---------------------------------------------------------------- helpers


def _same_secret(given: str, expected: str) -> bool:
    # Hashes have one length, so the comparison does not reveal how long the secret is.
    return hmac.compare_digest(hash_token(given), hash_token(expected))


def _record(
    db: Session,
    action: str,
    summary: str,
    *,
    source: str = "api",
    session: AuthSession | None = None,
    facts: Json | None = None,
) -> None:
    """`session`: the sign-in that this event is about, when the request did not come with it."""
    activity.record(
        db,
        actor=activity.OWNER,
        action=action,
        target_type="account",
        summary=summary,
        source=source,
        facts=facts,
        browser=None if session is None else Browser(session.client_label, session.id),
    )


def _record_refusal(action: str, summary: str, *, client_label: str | None = None) -> None:
    """`client_label`: for a browser that is not signed in."""
    # Its own transaction: the error that follows rolls the request back.
    with session_scope() as db:
        activity.record(
            db,
            actor=activity.APP,
            action=action,
            target_type="account",
            outcome="failed",
            summary=summary,
            source="api",
            # The event is of the app, so the browser is named here.
            browser=Browser(client_label, None) if client_label else current_browser(),
        )
