"""Scans: starting one, and how the last ones went."""

from uuid import UUID

from fastapi import APIRouter, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.core.db import DbSession
from runback.core.errors import InvalidRequest, NotFound
from runback.core.pagination import Page, PageCursor, PageLimit, decode_list_cursor, encode_list_cursor
from runback.sources import registration
from runback.sources.models import Dataset, Entry, ScanError, ScanRun, Source
from runback.sources.scan_requests import ScanRequest, request_scan_as_owner
from runback.sources.schemas_scans import ScanAsk, ScanErrorOut, ScanJobOut, ScanRunOut

router = APIRouter(tags=["sources"])


@router.post("/sources/scan", status_code=status.HTTP_202_ACCEPTED)
def start_scan(body: ScanAsk, db: DbSession) -> ScanJobOut:
    """Asking again while the same scan waits joins that one."""
    named = [target for target in (body.source_id, body.dataset_id, body.entry_id) if target is not None]

    if len(named) > 1:
        raise InvalidRequest("Name one source, one dataset or one file, not several.", code="scan_target")

    if not named:
        return ScanJobOut.of(request_scan_as_owner(db, ScanRequest(), "everything"))

    if body.source_id is not None:
        source = registration.get_source(db, body.source_id)
        _require_active(source)

        return ScanJobOut.of(
            request_scan_as_owner(db, ScanRequest(source_ids=[source.id]), source.display_name)
        )

    dataset = _dataset(db, body)
    _require_active(db.get_one(Source, dataset.source_id))

    return ScanJobOut.of(
        request_scan_as_owner(db, ScanRequest(dataset_ids=[dataset.id]), dataset.display_name)
    )


@router.get("/sources/scans/{scan_run_id}/errors")
def list_scan_errors(
    scan_run_id: UUID, db: DbSession, limit: PageLimit = 50, cursor: PageCursor = None
) -> Page[ScanErrorOut]:
    statement = select(ScanError).where(ScanError.scan_run_id == scan_run_id).order_by(ScanError.id)

    if cursor is not None:
        [after_id] = decode_list_cursor("scan_errors", cursor, [UUID])
        statement = statement.where(ScanError.id > after_id)

    errors = db.scalars(statement.limit(limit + 1)).all()
    page = errors[:limit]

    return Page(
        items=[ScanErrorOut.of(error) for error in page],
        next_cursor=encode_list_cursor("scan_errors", [page[-1].id]) if len(errors) > limit else None,
    )


@router.get("/sources/{source_id}/scans")
def list_scans(
    source_id: UUID, db: DbSession, limit: PageLimit = 50, cursor: PageCursor = None
) -> Page[ScanRunOut]:
    """Newest first."""
    statement = (
        select(ScanRun)
        .join(Dataset, Dataset.id == ScanRun.dataset_id)
        .where(Dataset.source_id == source_id)
        .order_by(ScanRun.id.desc())
    )

    if cursor is not None:
        [after_id] = decode_list_cursor("scans", cursor, [UUID])
        statement = statement.where(ScanRun.id < after_id)

    runs = db.scalars(statement.limit(limit + 1)).all()
    page = runs[:limit]

    return Page(
        items=[ScanRunOut.of(run) for run in page],
        next_cursor=encode_list_cursor("scans", [page[-1].id]) if len(runs) > limit else None,
    )


def _dataset(db: Session, body: ScanAsk) -> Dataset:
    dataset_id = body.dataset_id

    if body.entry_id is not None:
        dataset_id = db.scalar(select(Entry.dataset_id).where(Entry.id == body.entry_id))

    dataset = None if dataset_id is None else db.get(Dataset, dataset_id)

    if dataset is None:
        raise NotFound("This folder does not exist.", code="folder_not_found")

    return dataset


def _require_active(source: Source) -> None:
    if source.removed_at is not None:
        raise NotFound("This source was removed. Add it again to scan it.", code="source_removed")
