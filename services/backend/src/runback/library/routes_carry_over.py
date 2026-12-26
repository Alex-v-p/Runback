"""Moving the owner's work to a new version of a file."""

from uuid import UUID

from fastapi import APIRouter

from runback.core.db import DbSession
from runback.library import (
    earlier_versions,
)

router = APIRouter(prefix="/library", tags=["library"])


@router.post("/items/{entry_id}/carry-over")
def carry_over_owner_data(
    db: DbSession, entry_id: UUID, given: earlier_versions.CarryOverInput
) -> earlier_versions.CarryOver:
    """Moves bookmarks, notes and position of a replaced version to the file as it is now."""
    return earlier_versions.carry_over(db, entry_id, given)
