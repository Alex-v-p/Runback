"""Whether a file can be read right now, asked before a download starts."""

from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, Field

from runback.core.db import DbSession
from runback.sources import availability
from runback.sources.availability import Change

router = APIRouter(tags=["sources"])


class ReadCheckOut(BaseModel):
    may_read: bool
    entry_id: UUID = Field(description="The record that stays, also when a joined number was asked for.")
    content_id: UUID | None
    from_entry_id: UUID | None = Field(
        description="Where it is read from: the file, or a place with the same bytes."
    )
    reason: availability.FileStateName | None = Field(description="Why not.")
    change: Change | None
    waits_for_confirmation: bool


@router.get("/sources/files/{entry_id}/read-check")
def check_file_read(entry_id: UUID, db: DbSession) -> ReadCheckOut:
    """Looks at the real file, for a few seconds at most."""
    return ReadCheckOut.model_validate(vars(availability.may_read(db, entry_id)))
