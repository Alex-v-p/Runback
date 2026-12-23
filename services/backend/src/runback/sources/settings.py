"""How often the library is scanned, and when a file counts as finished. The owner can change both."""

from datetime import timedelta

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from runback.core import clock
from runback.core.models import AppSetting

SCAN_SETTINGS_KEY = "sources.scanning"


class ScanSettings(BaseModel):
    # None: no regular rescans. Scans the owner asks for always work.
    rescan_minutes: int | None = Field(default=60, ge=1, le=7 * 24 * 60)
    # A file that changed more recently than this may still be written to.
    stable_after_seconds: int = Field(default=120, ge=5, le=3600)

    @property
    def stable_after(self) -> timedelta:
        return timedelta(seconds=self.stable_after_seconds)


def load_scan_settings(db: Session) -> ScanSettings:
    saved = db.get(AppSetting, SCAN_SETTINGS_KEY)

    if saved is None:
        return ScanSettings()

    try:
        return ScanSettings.model_validate(saved.value)
    except ValidationError:
        return ScanSettings()


def save_scan_settings(db: Session, settings: ScanSettings) -> None:
    values = {"value": settings.model_dump(), "updated_at": clock.now()}

    db.execute(
        insert(AppSetting)
        .values(key=SCAN_SETTINGS_KEY, **values)
        .on_conflict_do_update(index_elements=[AppSetting.key], set_=values)
    )
    db.expire_all()


def rescan_interval(db: Session) -> timedelta | None:
    minutes = load_scan_settings(db).rescan_minutes

    return None if minutes is None else timedelta(minutes=minutes)
