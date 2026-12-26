"""Searches the owner keeps. They run again when opened; the results are not frozen.

Search words are the owner's own business: they are in the saved search only, never in the history.
"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.core import clock
from runback.core.db import Json
from runback.core.errors import Conflict, NotFound
from runback.library.filters import ItemFilters, SortDirection, SortKey
from runback.library.history import record_change
from runback.library.inputs import RequiredTitle, SearchText
from runback.library.models import SavedSearch

SCOPE_FIELDS = {"source_id", "folder_id"}


class SearchDefinition(BaseModel):
    """What a search looks for. Without a sort, the best match comes first."""

    model_config = ConfigDict(extra="forbid")

    q: SearchText = ""
    filters: ItemFilters = Field(default_factory=ItemFilters)
    sort: SortKey | None = None
    direction: SortDirection = "asc"


class SavedSearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: RequiredTitle
    search: SearchDefinition


class SavedSearchEdit(BaseModel):
    """Fields that are left out stay as they are."""

    model_config = ConfigDict(extra="forbid")

    name: RequiredTitle | None = None
    search: SearchDefinition | None = None


class LibrarySavedSearch(BaseModel):
    id: UUID
    name: str
    search: SearchDefinition
    created_at: datetime
    updated_at: datetime


class SavedSearchChange(BaseModel):
    saved_search: LibrarySavedSearch
    event_id: UUID | None = Field(description="Give it to undo; null when nothing changed.")


class SavedSearchRemoval(BaseModel):
    event_id: UUID


def list_saved_searches(db: Session) -> list[LibrarySavedSearch]:
    rows = db.scalars(
        select(SavedSearch)
        .where(SavedSearch.deleted_at.is_(None))
        .order_by(SavedSearch.created_at.desc(), SavedSearch.id.desc())
    )

    return [_to_view(row) for row in rows]


def open_saved_search(db: Session, saved_search_id: UUID) -> LibrarySavedSearch:
    return _to_view(_live_search(db, saved_search_id))


def add_saved_search(db: Session, given: SavedSearchInput) -> SavedSearchChange:
    row = SavedSearch(name=given.name, **_columns(given.search))
    db.add(row)
    db.flush()

    return _recorded(db, row, "saved_search.added", f"Saved the search {row.name}", _state_to_undo(row))


def change_saved_search(
    db: Session, saved_search_id: UUID, given: SavedSearchEdit, *, corrects_event_id: UUID | None = None
) -> SavedSearchChange:
    row = _live_search(db, saved_search_id)
    old_name = row.name
    renamed = given.name is not None and given.name != old_name
    redefined = given.search is not None and given.search != _to_view(row).search

    if not renamed and not redefined:
        return SavedSearchChange(saved_search=_to_view(row), event_id=None)

    if given.name is not None:
        row.name = given.name

    if given.search is not None:
        for name, value in _columns(given.search).items():
            setattr(row, name, value)

    row.updated_at = clock.now()
    db.flush()

    # What it searches for is left out on purpose: only that it changed is recorded.
    changes: Json = {"name": (old_name, row.name)} if renamed else {}

    if redefined:
        changes["search_changed"] = True

    summary = (
        f"Renamed the saved search {old_name} to {row.name}"
        if renamed
        else f"Changed the saved search {row.name}"
    )

    return _recorded(db, row, "saved_search.changed", summary, changes, corrects_event_id)


def remove_saved_search(
    db: Session, saved_search_id: UUID, *, corrects_event_id: UUID | None = None
) -> SavedSearchRemoval:
    row = _live_search(db, saved_search_id)
    row.deleted_at = clock.now()
    db.flush()
    change = _recorded(
        db,
        row,
        "saved_search.removed",
        f"Removed the saved search {row.name}",
        corrects_event_id=corrects_event_id,
    )
    assert change.event_id is not None

    return SavedSearchRemoval(event_id=change.event_id)


def restore_saved_search(
    db: Session, saved_search_id: UUID, *, corrects_event_id: UUID | None = None
) -> SavedSearchChange:
    row = db.scalar(select(SavedSearch).where(SavedSearch.id == saved_search_id).with_for_update())

    if row is None:
        raise NotFound("This saved search is not in the library.")

    if row.deleted_at is None:
        raise Conflict("This saved search is already back.", code="not_removed")

    row.deleted_at = None
    db.flush()

    return _recorded(
        db,
        row,
        "saved_search.restored",
        f"Brought back the saved search {row.name}",
        _state_to_undo(row),
        corrects_event_id=corrects_event_id,
    )


def _state_to_undo(row: SavedSearch) -> Json:
    """The time tells whether the search changed since, without putting its words in the history."""
    return {"name": (None, row.name), "updated_at": row.updated_at}


def _live_search(db: Session, saved_search_id: UUID) -> SavedSearch:
    row = db.scalar(
        select(SavedSearch)
        .where(SavedSearch.id == saved_search_id, SavedSearch.deleted_at.is_(None))
        .with_for_update()
    )

    if row is None:
        raise NotFound("This saved search is not in the library.")

    return row


def _columns(search: SearchDefinition) -> Json:
    """`scope` says where to look, `filters` holds the rest. Defaults are left out."""
    values = search.filters.model_dump(mode="json", exclude_defaults=True)
    filters = {name: value for name, value in values.items() if name not in SCOPE_FIELDS}

    folder_id = values.get("folder_id")

    return {
        "words": search.q or None,
        "place": {"kind": "folder", "id": folder_id} if folder_id else None,
        "scope": {name: value for name, value in values.items() if name in SCOPE_FIELDS},
        "filters": filters,
        "sort": f"{search.sort}:{search.direction}" if search.sort else None,
    }


def _to_view(row: SavedSearch) -> LibrarySavedSearch:
    values = {**(row.scope or {}), **(row.filters or {})}
    sort, _, direction = (row.sort or "").partition(":")

    return LibrarySavedSearch(
        id=row.id,
        name=row.name,
        search=SearchDefinition.model_validate(
            {"q": row.words or "", "filters": values, "sort": sort or None, "direction": direction or "asc"}
        ),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _recorded(
    db: Session,
    row: SavedSearch,
    action: str,
    summary: str,
    changes: Json | None = None,
    corrects_event_id: UUID | None = None,
) -> SavedSearchChange:
    event = record_change(
        db,
        action,
        target_type="saved_search",
        target_id=row.id,
        target_label=row.name,
        summary=summary,
        changes=changes,
        corrects_event_id=corrects_event_id,
    )

    return SavedSearchChange(saved_search=_to_view(row), event_id=event.id)
