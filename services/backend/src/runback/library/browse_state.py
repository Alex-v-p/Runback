"""How the owner left a list: order, view and place. One row per list."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import Path
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from runback.core import clock
from runback.library.filters import SortDirection, SortKey
from runback.library.models import BrowseState

# The kind of list and the id of what it lists, so nothing the owner typed ends up in a key.
BrowseKey = Annotated[
    str,
    Path(
        pattern=r"^[a-z][a-z_]{0,39}(:[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12})?$",
        description="Such as `sources` or `folder:<id>`.",
    ),
]


class BrowseStateValues(BaseModel):
    model_config = ConfigDict(extra="forbid")

    view: Literal["list", "grid"] | None = None
    sort: SortKey | None = None
    direction: SortDirection | None = None
    anchor_id: UUID | None = Field(None, description="The item that was at the top of the screen.")
    offset_px: int | None = Field(None, ge=-100_000, le=100_000, description="How far past its top.")


def read_browse_state(db: Session, key: str) -> BrowseStateValues:
    """Empty for a list that was not opened before."""
    row = db.get(BrowseState, key)

    return BrowseStateValues.model_validate(row.state) if row else BrowseStateValues()


def save_browse_state(db: Session, key: str, state: BrowseStateValues) -> None:
    values = {"state": state.model_dump(mode="json", exclude_none=True), "updated_at": clock.now()}
    statement = insert(BrowseState).values(key=key, **values)
    db.execute(statement.on_conflict_do_update(index_elements=[BrowseState.key], set_=values))
