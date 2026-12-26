"""Settings of the account that follow the owner to every browser."""

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, model_validator
from sqlalchemy import literal
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.orm import Session

from runback.core import clock
from runback.core.models import AppSetting

PREFERENCES_KEY = "preferences"

# "system" follows the device.
Theme = Literal["dark", "light", "system"]


PdfFit = Literal["width", "page"]


class Preferences(BaseModel):
    model_config = ConfigDict(extra="ignore")

    # Accounts from before dark was the start have "system" stored by a migration.
    theme: Theme = "dark"
    single_keys: bool = True
    keep_messages: bool = False
    # What the viewers of pictures, PDFs and other files remember.
    viewer_details: bool = True
    viewer_outline: bool = False
    pdf_page_list: bool = True
    pdf_fit: PdfFit = "width"


class PreferencesUpdate(BaseModel):
    """What a browser sends: only the settings it changes. A misspelled or empty one is refused, so that
    a request never looks saved while it changed nothing."""

    model_config = ConfigDict(extra="forbid")

    theme: Theme | None = None
    single_keys: bool | None = None
    keep_messages: bool | None = None
    viewer_details: bool | None = None
    viewer_outline: bool | None = None
    pdf_page_list: bool | None = None
    pdf_fit: PdfFit | None = None

    @model_validator(mode="after")
    def _require_a_change(self) -> Self:
        if not self.model_fields_set or any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("give at least one setting, each with a value")

        return self


def get_preferences(db: Session) -> Preferences:
    stored = db.get(AppSetting, PREFERENCES_KEY)

    return Preferences() if stored is None else Preferences.model_validate(stored.value)


def save_preferences(db: Session, update: PreferencesUpdate) -> Preferences:
    changed = update.model_dump(mode="json", exclude_unset=True)
    first_value = Preferences.model_validate(changed).model_dump(mode="json")

    # Merged by the database, so two browsers that change different settings at once both keep theirs.
    value = db.execute(
        insert(AppSetting)
        .values(key=PREFERENCES_KEY, value=first_value)
        .on_conflict_do_update(
            index_elements=[AppSetting.key],
            set_={
                "value": AppSetting.value.op("||")(literal(changed, JSONB)),
                "updated_at": clock.now(),
            },
        )
        .returning(AppSetting.value)
    ).scalar_one()

    return Preferences.model_validate(value)


def start_preferences(db: Session) -> None:
    """For a new account, so that it has its settings written down from the first day."""
    value = Preferences().model_dump(mode="json")

    db.execute(insert(AppSetting).values(key=PREFERENCES_KEY, value=value).on_conflict_do_nothing())
