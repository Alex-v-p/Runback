"""Lists of files and folders."""

from typing import Annotated

from fastapi import APIRouter, Query

from runback.core.db import DbSession
from runback.library import (
    items,
)

router = APIRouter(prefix="/library", tags=["library"])


@router.get("/items")
def list_library_items(db: DbSession, query: Annotated[items.ItemListQuery, Query()]) -> items.ItemPage:
    """Files and folders: of one folder, or of the whole library with filters."""
    return items.list_items(db, query)
