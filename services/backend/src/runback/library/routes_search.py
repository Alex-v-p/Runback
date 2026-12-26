"""Search and quick open."""

from typing import Annotated

from fastapi import APIRouter, Query

from runback.core.db import DbSession
from runback.library import search as library_search
from runback.library.inputs import SearchText

router = APIRouter(prefix="/library", tags=["library"])


@router.get("/search")
def search_library(
    db: DbSession, query: Annotated[library_search.SearchQuery, Query()]
) -> library_search.SearchResults:
    """The first hits of every kind of result, with the number of all."""
    return library_search.search(db, query)


@router.get("/search/{group}")
def search_library_group(
    db: DbSession,
    group: library_search.SearchGroupName,
    query: Annotated[library_search.SearchGroupQuery, Query()],
) -> library_search.SearchHitPage:
    """All hits of one kind, page by page."""
    return library_search.search_group(db, group, query, limit=query.limit, cursor=query.cursor)


@router.get("/quick-open")
def quick_open(
    db: DbSession, q: Annotated[SearchText, Query()], limit: Annotated[int, Query(ge=1, le=50)] = 12
) -> list[library_search.QuickOpenHit]:
    """Games, folders, recordings and saved searches by name."""
    return library_search.quick_open(db, q, limit=limit)
