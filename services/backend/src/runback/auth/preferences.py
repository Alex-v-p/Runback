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


def get_preferences(db: Session) -> Preferences:
    stored = db.get(AppSetting, PREFERENCES_KEY)

    return Preferences() if stored is None else Preferences.model_validate(stored.value)


def save_preferences(db: Session, preferences: Preferences) -> Preferences:
    value = preferences.model_dump(mode="json")

    db.execute(
        insert(AppSetting)
        .values(key=PREFERENCES_KEY, value=value)
        .on_conflict_do_update(
            index_elements=[AppSetting.key], set_={"value": value, "updated_at": clock.now()}
        )
    )

    return preferences
