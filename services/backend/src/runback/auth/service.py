"""The single account and its server-side sessions: setup, sign-in, sign-out and password changes."""

import hashlib
import hmac
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from sqlalchemy import ColumnElement, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from runback.activity import service as activity
from runback.activity.models import ActivityEvent
from runback.auth import known_devices, limits, passwords, preferences
from runback.auth.models import OWNER_ID, AuthSession, EndReason, Owner
from runback.core import clock
from runback.core.browser import Browser, current_browser
from runback.core.config import get_settings
from runback.core.db import Json, about_to_save, session_scope
from runback.core.errors import AppError, Conflict, Forbidden, InvalidRequest, NotFound
from runback.core.models import AppSetting

TOKEN_BYTES = 32

# How stale `last_seen_at` may get, so that media range requests do not each write a row.
SEEN_INTERVAL = timedelta(minutes=5)

# The value in `.env.example`, which anyone can read.
PLACEHOLDER_SETUP_TOKEN = "demo-placeholder-setup-token"

SETUP_FINISHED_KEY = "setup_finished"

SetupCodeState = Literal["usable", "missing", "example", "too_short"]

# What the signed-out pages may tell about the sign-in that a browser still has a cookie of.
EndedBecause = EndReason | Literal["not_used", "too_old"]

# Outside demo mode. A right token works whatever the limits say, so its length has to stop guessing.
MIN_SETUP_TOKEN_LENGTH = 20

RESET_CODE_KEY = "password_reset_code"
RESET_CODE_LIFETIME = timedelta(minutes=15)
# No 0, 1, I or O: the owner copies the code by hand.
RESET_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
RESET_CODE_LENGTH = 16


SETUP_UNAVAILABLE_DETAILS: dict[SetupCodeState, str] = {
    "missing": "Set RUNBACK_SETUP_TOKEN to a long random value on the server, then restart Runback.",
    "example": (
        "RUNBACK_SETUP_TOKEN still holds the example value. Set a long random value on the server, "
        "then restart Runback."
    ),
    "too_short": (
        f"RUNBACK_SETUP_TOKEN is too short. Set a random value of at least {MIN_SETUP_TOKEN_LENGTH} "
        "characters on the server, then restart Runback."
    ),
}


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


def why_signed_out(db: Session, token: str) -> EndedBecause | None:
    """None when the sign-in of this token still works, or is not known."""
    session = db.scalars(select(AuthSession).where(AuthSession.token_hash == hash_token(token))).one_or_none()

    if session is None:
        return None

    # The limit that was reached first is what ended it, however late the browser comes back.
    idle_end = session.last_seen_at + timedelta(days=get_settings().session_idle_days)
    age_end = session.created_at + timedelta(days=get_settings().session_max_days)
    limit_reason: EndedBecause = "too_old" if age_end <= idle_end else "not_used"

    if session.revoked_at is not None:
        # "Sign out all others" also marks sign-ins that had run out: those ended by themselves.
        return limit_reason if min(idle_end, age_end) <= session.revoked_at else session.end_reason

    if db.scalar(select(AuthSession.id).where(AuthSession.id == session.id, *_still_active())) is not None:
        return None

    return limit_reason


def list_sessions(db: Session) -> list[AuthSession]:
    statement = select(AuthSession).where(*_still_active()).order_by(AuthSession.last_seen_at.desc())

    return list(db.scalars(statement))


def sign_out(db: Session, session: AuthSession) -> None:
    session.revoked_at = clock.now()
    session.end_reason = "sign_out"

    _record(db, "auth.sign_out", "Signed out.", session=session)


def end_session(db: Session, session_id: UUID) -> None:
    """Signing out a device that is signed out already counts as done."""
    session = db.scalars(
        select(AuthSession).where(AuthSession.id == session_id, *_still_active()).with_for_update()
    ).one_or_none()

    if session is None:
        if db.get(AuthSession, session_id) is None:
            raise NotFound("That device is not known.")

        return

    session.revoked_at = clock.now()
    session.end_reason = "other_device"

    _record(
        db, "auth.session_ended", "Signed out a device.", facts={"signed_out": [_device_of_then(session)]}
    )


def end_other_sessions(db: Session, current: AuthSession) -> list[AuthSession]:
    """Signs out every device but this one, all or none, and returns those that were signed in."""
    # A sign-in holds a shared lock on the owner until it is saved, so none can slip past this.
    db.get_one(Owner, OWNER_ID, with_for_update=True)
    ended = [session for session in list_sessions(db) if session.id != current.id]

    # Also those that ran out: a longer setting later on must not bring one of them back.
    db.execute(
        update(AuthSession)
        .where(AuthSession.revoked_at.is_(None), AuthSession.id != current.id)
        .values(revoked_at=clock.now(), end_reason="other_device")
    )

    if not ended:
        return []

    parent = _record(
        db,
        "auth.other_sessions_ended",
        "Signed out all other devices.",
        facts={"signed_out": [_device_of_then(session) for session in ended]},
    )

    for session in ended:
        _record(
            db,
            "auth.session_ended",
            "Signed out a device.",
            facts={"signed_out": [_device_of_then(session)]},
            parent_event_id=parent.id,
        )

    return ended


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
        # Also checked here, so that a shorter setting holds at once.
        AuthSession.last_seen_at > now - timedelta(days=get_settings().session_idle_days),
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


def setup_code_state() -> SetupCodeState:
    """Whether the deployment's settings allow a first setup."""
    settings = get_settings()
    # Spaces alone are no secret, and spaces around the example value do not make it one.
    token = settings.setup_token.get_secret_value().strip() if settings.setup_token else ""

    if token == "":
        return "missing"

    if settings.mode == "demo":
        return "usable"

    if token == PLACEHOLDER_SETUP_TOKEN:
        return "example"

    return "too_short" if len(token) < MIN_SETUP_TOKEN_LENGTH else "usable"


def is_setup_finished(db: Session) -> bool:
    """Whether the folders were chosen, or put off. Accounts from before this was kept are finished."""
    stored = db.get(AppSetting, SETUP_FINISHED_KEY)

    return stored is None or stored.value is True


def mark_setup_finished(db: Session) -> None:
    """For the call that saves the folder choice, "Choose folders later" and "Open the demo library"."""
    db.execute(
        insert(AppSetting)
        .values(key=SETUP_FINISHED_KEY, value=True)
        .on_conflict_do_update(index_elements=[AppSetting.key], set_={"value": True})
    )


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

    if setup_code_state() != "usable":
        raise Forbidden(SETUP_UNAVAILABLE_DETAILS[setup_code_state()], code="setup_unavailable")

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
        preferences.start_preferences(db)
        db.add(AppSetting(key=SETUP_FINISHED_KEY, value=False))
        _record(db, "auth.setup", "Set up Runback and chose a password.", session=signed_in.issued.session)
        about_to_save(db)

        return signed_in


def _already_set_up() -> Conflict:
    return Conflict("Runback is already set up. Sign in instead.", code="already_set_up")


# ---------------------------------------------------------------- sign-in


def sign_in(
    *,
    password: str,
    client_key: str,
    client_label: str | None,
    device_token: str | None = None,
    replaces: UUID | None = None,
) -> SignedIn:
    """`replaces`: the sign-in of a first try with the same request number, whose answer got lost. Its
    cookie cannot be sent again, so it ends and this one takes its place, without a new line in the
    history. When it was not signed in any more, somebody ended it, and this one gets its own line. The
    password is checked and counted like any other."""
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

                if replaces is None or not _end_replaced_session(db, replaces):
                    _record(db, "auth.sign_in", "Signed in.", session=signed_in.issued.session)

                about_to_save(db)

                return signed_in

    _record_refusal("auth.sign_in", "A sign-in with a wrong password was refused.", client_label=client_label)

    raise SignInFailed("That password is not right.")


# ---------------------------------------------------------------- password


def check_password_change(db: Session, *, current_password: str, new_password: str, client_key: str) -> None:
    """Says whether a change would work, before the page asks "Change your password?". Changes nothing,
    but counts as a try like the change itself."""
    passwords.require_acceptable(new_password)

    owner = db.get_one(Owner, OWNER_ID)
    _require_current_password(owner, current_password, new_password, client_key)


def change_password(db: Session, *, current_password: str, new_password: str, client_key: str) -> None:
    """Ends every session, the caller's included."""
    passwords.require_acceptable(new_password)

    # The reset code before the owner, the order in which a reset locks them: two at once then wait for
    # each other instead of ending in a deadlock.
    db.get(AppSetting, RESET_CODE_KEY, with_for_update=True)
    owner = db.get_one(Owner, OWNER_ID, with_for_update=True)
    _require_current_password(owner, current_password, new_password, client_key)

    ended = _replace_password(db, owner, new_password, "password_changed")
    _record(
        db,
        "auth.password_changed",
        "Changed the password and signed out all devices.",
        facts={"signed_out": [_device_of_then(session) for session in ended]},
    )


def _require_current_password(
    owner: Owner, current_password: str, new_password: str, client_key: str
) -> None:
    # A stolen session must not allow unlimited guessing of the password.
    attempt_id = limits.begin_attempt("password_change", client_key)

    if not passwords.password_matches(owner.password_hash, current_password):
        _record_refusal("auth.password_changed", "A password change with a wrong password was refused.")

        # Not a 401: the session is still good.
        raise InvalidRequest("Your current password is not right.", code="wrong_password")

    # Its own transaction: the try was right also when the request is refused after this.
    with session_scope() as db:
        limits.attempt_succeeded(db, attempt_id)

    # Only said to somebody who knows the current password.
    if passwords.is_same_password(current_password, new_password):
        raise InvalidRequest("This is already your password. Choose a different one.", code="same_password")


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
            about_to_save(db)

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


def _end_replaced_session(db: Session, session_id: UUID) -> bool:
    """False when it was not signed in any more."""
    ended = db.execute(
        update(AuthSession)
        .where(AuthSession.id == session_id, *_still_active())
        .values(revoked_at=clock.now(), end_reason="sign_out")
        .returning(AuthSession.id)
    ).one_or_none()

    return ended is not None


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
    parent_event_id: UUID | None = None,
) -> ActivityEvent:
    """`session`: the sign-in that this event is about, when the request did not come with it."""
    return activity.record(
        db,
        actor=activity.OWNER,
        action=action,
        target_type="account",
        summary=summary,
        source=source,
        facts=facts,
        parent_event_id=parent_event_id,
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
