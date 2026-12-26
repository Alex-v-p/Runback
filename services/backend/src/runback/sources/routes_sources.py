"""Sources, their settings and their work."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from fastapi import APIRouter, FastAPI, status
from sqlalchemy.orm import Session

from runback.core.config import get_settings
from runback.core.db import DbSession, session_scope
from runback.core.errors import NotFound
from runback.sources import registration, work
from runback.sources.mounts import ensure_sources_are_read_only
from runback.sources.overview import source_overviews
from runback.sources.scan_requests import ScanRequest, request_scan
from runback.sources.schemas_sources import (
    AvailableFolderOut,
    AvailableFoldersOut,
    RetryAsk,
    RetryOut,
    SourceAdd,
    SourceEdit,
    SourceListOut,
    SourceOut,
    WorkOut,
)
from runback.sources.settings import ScanSettings, load_scan_settings, save_scan_settings


@asynccontextmanager
async def prepare_sources(_app: FastAPI) -> AsyncIterator[None]:
    """Runs when the API starts, after it checked the library mode."""
    settings = get_settings()
    ensure_sources_are_read_only(settings)

    with session_scope() as db:
        added = registration.register_demo_sources(db, settings)

        if added:
            request_scan(db, ScanRequest(), trigger="added")

    yield


router = APIRouter(tags=["sources"], lifespan=prepare_sources)


@router.get("/sources")
def list_sources(db: DbSession, include_removed: bool = False) -> SourceListOut:
    return SourceListOut(
        items=[SourceOut.of(item) for item in source_overviews(db, include_removed=include_removed)]
    )


@router.post("/sources", status_code=status.HTTP_201_CREATED)
def add_source(body: SourceAdd, db: DbSession) -> SourceOut:
    """Also adds a removed source again, with its files and everything the owner made for them."""
    source = registration.add_source(db, body.root_path, body.display_name)
    request_scan(db, ScanRequest(source_ids=[source.id]), trigger="added")

    return _source(db, source.id)


@router.get("/sources/available")
def list_available_folders(db: DbSession) -> AvailableFoldersOut:
    """The folders that this computer made visible to Runback."""
    return AvailableFoldersOut(
        items=[AvailableFolderOut.of(folder) for folder in registration.available_folders(db)]
    )


@router.get("/sources/settings")
def get_scan_settings(db: DbSession) -> ScanSettings:
    return load_scan_settings(db)


@router.put("/sources/settings")
def update_scan_settings(body: ScanSettings, db: DbSession) -> ScanSettings:
    save_scan_settings(db, body)

    return load_scan_settings(db)


@router.get("/sources/{source_id}")
def get_source(source_id: UUID, db: DbSession) -> SourceOut:
    return _source(db, source_id)


@router.patch("/sources/{source_id}")
def rename_source(source_id: UUID, body: SourceEdit, db: DbSession) -> SourceOut:
    registration.rename_source(db, source_id, body.display_name)

    return _source(db, source_id)


@router.post("/sources/{source_id}/remove")
def remove_source(source_id: UUID, db: DbSession) -> SourceOut:
    """Takes a source out of Runback. The recordings stay where they are, and adding it again brings
    everything back.
    """
    registration.remove_source(db, source_id)

    return _source(db, source_id)


@router.post("/sources/{source_id}/restore")
def restore_source(source_id: UUID, db: DbSession) -> SourceOut:
    registration.restore_source(db, source_id)
    request_scan(db, ScanRequest(source_ids=[source_id]), trigger="added")

    return _source(db, source_id)


@router.get("/sources/{source_id}/work")
def list_source_work(source_id: UUID, db: DbSession) -> list[WorkOut]:
    """Waiting, running and failed work, by kind, with the latest failures."""
    return [WorkOut.of(item) for item in work.work_of_source(db, source_id)]


@router.post("/sources/{source_id}/work/retry")
def retry_source_work(source_id: UUID, body: RetryAsk, db: DbSession) -> RetryOut:
    return RetryOut(queued=work.retry_failed(db, source_id, job_id=body.job_id, kind=body.kind))


def _source(db: Session, source_id: UUID) -> SourceOut:
    db.flush()
    found = source_overviews(db, source_id=source_id)

    if not found:
        raise NotFound("This source does not exist.", code="source_not_found")

    return SourceOut.of(found[0])
