"""Whether the app is up (public), and what it is (signed in)."""

from importlib.metadata import version
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from runback.core.config import LibraryMode, get_settings
from runback.core.db import DbSession
from runback.core.errors import Unavailable

public_router = APIRouter(tags=["app"])
router = APIRouter(tags=["app"])


class Health(BaseModel):
    status: Literal["ok"] = "ok"


class AppInfo(BaseModel):
    mode: LibraryMode
    version: str
    time_zone: str


@public_router.get("/health")
def get_health(db: DbSession) -> Health:
    """Public, so it says nothing but whether the app can do its work."""
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError as error:
        raise Unavailable("The database does not answer.", code="database_unavailable") from error

    return Health()


@router.get("/app-info")
def get_app_info() -> AppInfo:
    settings = get_settings()

    return AppInfo(mode=settings.mode, version=version("runback"), time_zone=settings.timezone)
