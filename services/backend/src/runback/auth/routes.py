from datetime import datetime, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from runback.api.security import CSRF_COOKIE, SESSION_COOKIE, CurrentSession
from runback.auth import known_devices, limits, passwords, preferences, service
from runback.auth.preferences import Preferences, PreferencesUpdate
from runback.core.config import get_settings
from runback.core.db import DbSession

router = APIRouter(tags=["auth"])

# Reachable without a session: setup status, setup, sign-in and password reset.
public_router = APIRouter(tags=["auth"])

# Outlives the session and signing out: it only tells that the owner signed in here before.
DEVICE_COOKIE = "runback_device"
DEVICE_COOKIE_PATH = "/api/auth"

COOKIE_GRACE = timedelta(days=30)

# These requests need no CSRF token: they are only accepted as JSON, which another site cannot send,
# and each one needs a secret that site does not have.

Password = Annotated[str, Field(max_length=passwords.MAX_LENGTH)]


class AuthStatus(BaseModel):
    """All a page may know before signing in (D43): nothing about the library."""

    setup_required: bool
    # The code on the server; only given while there is no password. Never the code itself.
    setup_code: service.SetupCodeState | None
    # False until the folders were chosen or put off.
    setup_finished: bool
    demo: bool
    # When true, browsers keep the sign-in only over HTTPS and on this computer itself.
    secure_cookies: bool
    session_idle_days: int
    session_max_days: int
    # Of signing in, for the address and browser that ask.
    sign_in_pause_seconds: int | None
    # Only for a browser that still sends the cookie of a sign-in that ended.
    signed_out_because: service.EndedBecause | None


class SetupRequest(BaseModel):
    setup_token: Annotated[str, Field(max_length=passwords.MAX_LENGTH)]
    password: Password


class SignInRequest(BaseModel):
    password: Password


class ResetRequest(BaseModel):
    code: Annotated[str, Field(max_length=100)]
    new_password: Password


class EndedDevice(BaseModel):
    id: UUID
    label: str | None


class EndedDevices(BaseModel):
    items: list[EndedDevice]


class PasswordChange(BaseModel):
    current_password: Password
    new_password: Password


class SignedInDevice(BaseModel):
    id: UUID
    label: str | None
    signed_in_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    current: bool


class SignedInDevices(BaseModel):
    items: list[SignedInDevice]


@public_router.get("/auth/status")
def get_auth_status(request: Request, db: DbSession) -> AuthStatus:
    settings = get_settings()
    setup_required = not service.is_set_up(db)
    session_token = request.cookies.get(SESSION_COOKIE)

    return AuthStatus(
        setup_required=setup_required,
        setup_code=service.setup_code_state() if setup_required else None,
        setup_finished=not setup_required and service.is_setup_finished(db),
        demo=settings.mode == "demo",
        secure_cookies=settings.cookie_secure,
        session_idle_days=settings.session_idle_days,
        session_max_days=settings.session_max_days,
        sign_in_pause_seconds=_sign_in_pause(db, request),
        signed_out_because=service.why_signed_out(db, session_token) if session_token else None,
    )


@public_router.post("/auth/setup", status_code=204)
def set_up_account(body: SetupRequest, request: Request, response: Response) -> None:
    replaces = _repeated_sign_in(request)

    if replaces is None:
        signed_in = service.set_up(
            setup_token=body.setup_token,
            password=body.password,
            client_key=_client_key(request),
            client_label=_client_label(request),
            device_token=request.cookies.get(DEVICE_COOKIE),
        )
    else:
        signed_in = _sign_in_with_password(request, body.password, replaces)

    _finish_sign_in(request, response, signed_in)


@public_router.post("/auth/sign-in", status_code=204)
def sign_in(body: SignInRequest, request: Request, response: Response) -> None:
    signed_in = _sign_in_with_password(request, body.password, _repeated_sign_in(request))

    _finish_sign_in(request, response, signed_in)


@public_router.post("/auth/reset-password", status_code=204)
def reset_password(body: ResetRequest, request: Request, response: Response) -> None:
    replaces = _repeated_sign_in(request)

    if replaces is None:
        signed_in = service.reset_password(
            code=body.code,
            new_password=body.new_password,
            client_key=_client_key(request),
            client_label=_client_label(request),
            device_token=request.cookies.get(DEVICE_COOKIE),
        )
    else:
        # The code is used up, and the password is saved: only the sign-in got lost.
        signed_in = _sign_in_with_password(request, body.new_password, replaces)

    _finish_sign_in(request, response, signed_in)


@router.post("/auth/sign-out", status_code=204)
def sign_out(db: DbSession, session: CurrentSession, response: Response) -> None:
    service.sign_out(db, session)
    _clear_cookies(response)


@router.post("/auth/password/check", status_code=204)
def check_password_change(body: PasswordChange, request: Request, db: DbSession) -> None:
    service.check_password_change(
        db,
        current_password=body.current_password,
        new_password=body.new_password,
        client_key=_client_key(request),
    )


@router.post("/auth/password", status_code=204)
def change_password(body: PasswordChange, request: Request, response: Response, db: DbSession) -> None:
    service.change_password(
        db,
        current_password=body.current_password,
        new_password=body.new_password,
        client_key=_client_key(request),
    )
    _clear_cookies(response)


@router.get("/auth/sessions")
def list_sessions(db: DbSession, current: CurrentSession) -> SignedInDevices:
    devices = [
        SignedInDevice(
            id=session.id,
            label=session.client_label,
            signed_in_at=session.created_at,
            last_seen_at=session.last_seen_at,
            expires_at=session.expires_at,
            current=session.id == current.id,
        )
        for session in service.list_sessions(db)
    ]

    return SignedInDevices(items=devices)


@router.post("/auth/sessions/sign-out-others")
def end_other_sessions(db: DbSession, current: CurrentSession) -> EndedDevices:
    ended = service.end_other_sessions(db, current)

    return EndedDevices(items=[EndedDevice(id=item.id, label=item.client_label) for item in ended])


@router.delete("/auth/sessions/{session_id}", status_code=204)
def end_session(session_id: UUID, db: DbSession) -> None:
    service.end_session(db, session_id)


@router.get("/preferences")
def get_preferences(db: DbSession) -> Preferences:
    return preferences.get_preferences(db)


@router.put("/preferences")
def save_preferences(body: PreferencesUpdate, db: DbSession) -> Preferences:
    return preferences.save_preferences(db, body)


def _sign_in_with_password(request: Request, password: str, replaces: UUID | None) -> service.SignedIn:
    return service.sign_in(
        password=password,
        client_key=_client_key(request),
        client_label=_client_label(request),
        device_token=request.cookies.get(DEVICE_COOKIE),
        replaces=replaces,
    )


def _repeated_sign_in(request: Request) -> UUID | None:
    """Set by `api.request_numbers` when this request worked before and its answer got lost."""
    return getattr(request.state, "repeats_sign_in", None)


def _finish_sign_in(request: Request, response: Response, signed_in: service.SignedIn) -> None:
    # Kept with the request number, to replace this sign-in if the answer gets lost.
    request.state.signed_in_session_id = signed_in.issued.session.id
    _set_cookies(response, signed_in)


def _sign_in_pause(db: DbSession, request: Request) -> int | None:
    device_token = request.cookies.get(DEVICE_COOKIE)
    device_id = known_devices.find(db, device_token) if device_token else None

    if device_id is None:
        return limits.pause_seconds(db, "sign_in", _client_key(request))

    return limits.pause_seconds(db, "known_device", str(device_id))


def _client_key(request: Request) -> str:
    # Uvicorn takes this from the header that the web container overwrites. Never read the header here.
    return request.client.host if request.client else "unknown"


def _client_label(request: Request) -> str:
    """A rough name such as "Firefox on Linux", to tell signed-in devices apart."""
    agent = request.headers.get("User-Agent", "")

    # Order matters: Edge also names Chrome, Chrome also names Safari, Android also names Linux.
    browsers = (("Edg/", "Edge"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"), ("Safari/", "Safari"))
    systems = (
        ("iPhone", "iPhone"),
        ("iPad", "iPad"),
        ("Android", "Android"),
        ("Windows", "Windows"),
        ("Mac OS", "Mac"),
        ("Linux", "Linux"),
    )
    browser = next((name for mark, name in browsers if mark in agent), "Unknown browser")
    system = next((name for mark, name in systems if mark in agent), None)

    return browser if system is None else f"{browser} on {system}"


def _set_cookies(response: Response, signed_in: service.SignedIn) -> None:
    # The server decides when a session really ends; the cookie only has to outlive it.
    # Longer than the sign-in, so that a browser can still be told why it ended (D43).
    lifetime = timedelta(days=get_settings().session_max_days) + COOKIE_GRACE
    max_age = int(lifetime.total_seconds())
    secure = get_settings().cookie_secure
    issued = signed_in.issued

    # No Domain: a cookie then belongs to one host name, so local stacks do not share sign-ins.
    response.set_cookie(
        SESSION_COOKIE, issued.token, max_age=max_age, secure=secure, httponly=True, samesite="strict"
    )
    # Readable by the web app, which repeats it in a header.
    response.set_cookie(CSRF_COOKIE, issued.csrf_token, max_age=max_age, secure=secure, samesite="strict")
    response.set_cookie(
        DEVICE_COOKIE,
        signed_in.device_token,
        max_age=int(known_devices.LIFETIME.total_seconds()),
        path=DEVICE_COOKIE_PATH,
        secure=secure,
        httponly=True,
        samesite="strict",
    )


def _clear_cookies(response: Response) -> None:
    secure = get_settings().cookie_secure

    response.delete_cookie(SESSION_COOKIE, secure=secure, httponly=True, samesite="strict")
    response.delete_cookie(CSRF_COOKIE, secure=secure, samesite="strict")
