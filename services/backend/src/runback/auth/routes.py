from datetime import datetime, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from runback.api.security import CSRF_COOKIE, SESSION_COOKIE, CurrentSession
from runback.auth import known_devices, passwords, preferences, service
from runback.auth.preferences import Preferences, PreferencesUpdate
from runback.core.config import get_settings
from runback.core.db import DbSession

router = APIRouter(tags=["auth"])

# Reachable without a session: setup status, setup, sign-in and password reset.
public_router = APIRouter(tags=["auth"])

# Outlives the session and signing out: it only tells that the owner signed in here before.
DEVICE_COOKIE = "runback_device"
DEVICE_COOKIE_PATH = "/api/auth"

# These requests need no CSRF token: they are only accepted as JSON, which another site cannot send,
# and each one needs a secret that site does not have.

Password = Annotated[str, Field(max_length=passwords.MAX_LENGTH)]


class AuthStatus(BaseModel):
    setup_required: bool
    # Why first setup cannot be done yet; only set while it is still required.
    setup_problem: str | None
    # When true, browsers keep the sign-in only over HTTPS and on this computer itself.
    secure_cookies: bool


class SetupRequest(BaseModel):
    setup_token: Annotated[str, Field(max_length=passwords.MAX_LENGTH)]
    password: Password


class SignInRequest(BaseModel):
    password: Password


class ResetRequest(BaseModel):
    code: Annotated[str, Field(max_length=100)]
    new_password: Password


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
def get_auth_status(db: DbSession) -> AuthStatus:
    setup_required = not service.is_set_up(db)

    return AuthStatus(
        setup_required=setup_required,
        setup_problem=service.setup_problem() if setup_required else None,
        secure_cookies=get_settings().cookie_secure,
    )


@public_router.post("/auth/setup", status_code=204)
def set_up_account(body: SetupRequest, request: Request, response: Response) -> None:
    signed_in = service.set_up(
        setup_token=body.setup_token,
        password=body.password,
        client_key=_client_key(request),
        client_label=_client_label(request),
        device_token=request.cookies.get(DEVICE_COOKIE),
    )

    _set_cookies(response, signed_in)


@public_router.post("/auth/sign-in", status_code=204)
def sign_in(body: SignInRequest, request: Request, response: Response) -> None:
    signed_in = service.sign_in(
        password=body.password,
        client_key=_client_key(request),
        client_label=_client_label(request),
        device_token=request.cookies.get(DEVICE_COOKIE),
    )

    _set_cookies(response, signed_in)


@public_router.post("/auth/reset-password", status_code=204)
def reset_password(body: ResetRequest, request: Request, response: Response) -> None:
    signed_in = service.reset_password(
        code=body.code,
        new_password=body.new_password,
        client_key=_client_key(request),
        client_label=_client_label(request),
        device_token=request.cookies.get(DEVICE_COOKIE),
    )

    _set_cookies(response, signed_in)


@router.post("/auth/sign-out", status_code=204)
def sign_out(db: DbSession, session: CurrentSession, response: Response) -> None:
    service.sign_out(db, session)
    _clear_cookies(response)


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


@router.delete("/auth/sessions/{session_id}", status_code=204)
def end_session(session_id: UUID, db: DbSession) -> None:
    service.end_session(db, session_id)


@router.get("/preferences")
def get_preferences(db: DbSession) -> Preferences:
    return preferences.get_preferences(db)


@router.put("/preferences")
def save_preferences(body: PreferencesUpdate, db: DbSession) -> Preferences:
    return preferences.save_preferences(db, body)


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
    max_age = int(timedelta(days=get_settings().session_max_days).total_seconds())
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
