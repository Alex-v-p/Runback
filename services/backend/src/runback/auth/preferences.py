"""Settings of the account that follow the owner to every browser."""

from typing import Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from runback.core import clock
from runback.core.models import AppSetting

PREFERENCES_KEY = "preferences"

# "system" follows the device.
Theme = Literal["dark", "light", "system"]


class Preferences(BaseModel):
    model_config = ConfigDict(extra="ignore")

    theme: Theme = "system"


class PreferencesUpdate(BaseModel):
    """What a browser sends. Stricter than what is read back from storage: a request that leaves a
    setting out or misspells it is refused instead of resetting that setting."""

    model_config = ConfigDict(extra="forbid")

    theme: Theme


def get_preferences(db: Session) -> Preferences:
    stored = db.get(AppSetting, PREFERENCES_KEY)

    return Preferences() if stored is None else Preferences.model_validate(stored.value)


def save_preferences(db: Session, update: PreferencesUpdate) -> Preferences:
    preferences = Preferences(theme=update.theme)
    value = preferences.model_dump(mode="json")

    db.execute(
        insert(AppSetting)
        .values(key=PREFERENCES_KEY, value=value)
        .on_conflict_do_update(
            index_elements=[AppSetting.key], set_={"value": value, "updated_at": clock.now()}
        )
    )

    return preferences
