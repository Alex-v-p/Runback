from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from fastapi import APIRouter, FastAPI, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.core.config import get_settings
from runback.core.db import DbSession, session_scope
from runback.core.enums import ReviewState
from runback.core.errors import InvalidRequest, NotFound
from runback.core.pagination import Page, PageCursor, PageLimit, decode_cursor, encode_cursor
from runback.sources import comparison, hiding, matches, registration, versions, work
from runback.sources.models import ContentMatch, Dataset, Entry, MatchReason, ScanError, ScanRun, Source
from runback.sources.mounts import ensure_sources_are_read_only
from runback.sources.overview import source_overviews
from runback.sources.scan import ScanRequest, confirm_question, request_scan, request_scan_as_owner
from runback.sources.schemas import (
    AvailableFolderOut,
    AvailableFoldersOut,
    CarryOverAsk,
    ChangedFileOut,
    ChangedFilesOut,
    DecisionAsk,
    DecisionOut,
    FileVersionOut,
    FileVersionsOut,
    FolderDecisionAsk,
    FolderMatchesOut,
    FolderMatchOut,
    HiddenFileOut,
    HideAsk,
    HideOut,
    MatchOut,
    RetryAsk,
    RetryOut,
    ScanAsk,
    ScanErrorOut,
    ScanJobOut,
    ScanRunOut,
    SourceAdd,
    SourceEdit,
    SourceListOut,
    SourceOut,
    WorkOut,
)
from runback.sources.service import announce_content_ready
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


# ---------------------------------------------------------------- sources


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


# ---------------------------------------------------------------- scans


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


@router.post("/sources/scans/{scan_run_id}/confirm", status_code=status.HTTP_202_ACCEPTED)
def confirm_scan(scan_run_id: UUID, db: DbSession) -> ScanJobOut:
    """The files that this scan missed are really gone. Runback looks again before it believes it."""
    return ScanJobOut.of(confirm_question(db, scan_run_id))


@router.get("/sources/scans/{scan_run_id}/errors")
def list_scan_errors(
    scan_run_id: UUID, db: DbSession, limit: PageLimit = 50, cursor: PageCursor = None
) -> Page[ScanErrorOut]:
    statement = select(ScanError).where(ScanError.scan_run_id == scan_run_id).order_by(ScanError.id)

    if cursor is not None:
        statement = statement.where(ScanError.id > _after("scan_errors", cursor))

    errors = db.scalars(statement.limit(limit + 1)).all()
    page = errors[:limit]

    return Page(
        items=[ScanErrorOut.of(error) for error in page],
        next_cursor=encode_cursor(["scan_errors", str(page[-1].id)]) if len(errors) > limit else None,
    )


# ---------------------------------------------------------------- pairs of files that may be the same


@router.get("/sources/matches")
def list_matches(
    db: DbSession,
    state: ReviewState = "suggested",
    reason: MatchReason | None = None,
    limit: PageLimit = 50,
    cursor: PageCursor = None,
) -> Page[MatchOut]:
    statement = select(ContentMatch).where(ContentMatch.state == state).order_by(ContentMatch.id)

    if reason is not None:
        statement = statement.where(ContentMatch.reason == reason)

    if cursor is not None:
        statement = statement.where(ContentMatch.id > _after("matches", cursor))

    found = db.scalars(statement.limit(limit + 1)).all()
    page = found[:limit]

    return Page(
        items=[MatchOut.of(match, *_files_of(db, match)) for match in page],
        next_cursor=encode_cursor(["matches", str(page[-1].id)]) if len(found) > limit else None,
    )


@router.get("/sources/matches/folders")
def list_folder_matches(db: DbSession) -> FolderMatchesOut:
    """The suggested moves, grouped by folder: a renamed year is one question."""
    return FolderMatchesOut(items=[FolderMatchOut.of(match) for match in matches.by_folder(db)])


@router.post("/sources/matches/decide")
def decide_matches(body: DecisionAsk, db: DbSession) -> DecisionOut:
    """All or none of them."""
    if body.decision == "suggested":
        return DecisionOut(decided=len(matches.undo_decision(db, body.match_ids, announce_content_ready)))

    return DecisionOut(decided=len(matches.decide(db, body.match_ids, body.decision, announce_content_ready)))


@router.post("/sources/matches/folders/decide")
def decide_folder_match(body: FolderDecisionAsk, db: DbSession) -> DecisionOut:
    for match in matches.by_folder(db):
        if (match.folder_id, match.other_folder_id) == (body.folder_id, body.other_folder_id):
            decided = matches.decide(db, match.match_ids, body.decision, announce_content_ready)

            return DecisionOut(decided=len(decided))

    raise NotFound("This suggestion no longer exists. Reload the list.", code="match_not_found")


@router.post("/sources/matches/{match_id}/compare", status_code=status.HTTP_202_ACCEPTED)
def compare_match(match_id: UUID, db: DbSession) -> ScanJobOut:
    """Reads both files completely. That can take long, so it only happens when asked."""
    return ScanJobOut.of(comparison.request_comparison(db, match_id))


# ---------------------------------------------------------------- files


@router.post("/sources/files/hide")
def hide_files(body: HideAsk, db: DbSession) -> HideOut:
    """Hides files from the library or shows them again. Nothing happens to the files themselves."""
    entries = hiding.set_hidden(db, body.entry_ids, body.hidden)

    return HideOut(items=[HiddenFileOut(entry_id=entry.id, hidden_at=entry.hidden_at) for entry in entries])


@router.get("/sources/files/changed")
def list_changed_files(db: DbSession) -> ChangedFilesOut:
    """Files that were replaced while bookmarks, notes or corrections sit on the earlier version."""
    return ChangedFilesOut(items=[ChangedFileOut.of(file) for file in versions.changed_files(db)])


@router.get("/sources/files/{entry_id}/versions")
def list_file_versions(entry_id: UUID, db: DbSession) -> FileVersionsOut:
    return _versions(versions.versions_of(db, entry_id))


@router.post("/sources/files/{entry_id}/carry-over")
def carry_file_version_over(entry_id: UUID, body: CarryOverAsk, db: DbSession) -> FileVersionsOut:
    """Moves bookmarks, notes, position and corrections from an earlier version to the current one."""
    return _versions(versions.carry_over(db, entry_id, body.from_content_id, announce_content_ready))


@router.post("/sources/files/{entry_id}/carry-over/undo")
def undo_file_version_carry_over(entry_id: UUID, db: DbSession) -> FileVersionsOut:
    return _versions(versions.undo_carry_over(db, entry_id, announce_content_ready))


# ---------------------------------------------------------------- one source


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
        statement = statement.where(ScanRun.id < _after("scans", cursor))

    runs = db.scalars(statement.limit(limit + 1)).all()
    page = runs[:limit]

    return Page(
        items=[ScanRunOut.of(run) for run in page],
        next_cursor=encode_cursor(["scans", str(page[-1].id)]) if len(runs) > limit else None,
    )


@router.get("/sources/{source_id}/work")
def list_source_work(source_id: UUID, db: DbSession) -> list[WorkOut]:
    """Waiting, running and failed work, by kind, with the latest failures."""
    return [WorkOut.of(item) for item in work.work_of_source(db, source_id)]


@router.post("/sources/{source_id}/work/retry")
def retry_source_work(source_id: UUID, body: RetryAsk, db: DbSession) -> RetryOut:
    return RetryOut(queued=work.retry_failed(db, source_id, job_id=body.job_id, kind=body.kind))


# ---------------------------------------------------------------- helpers


def _source(db: Session, source_id: UUID) -> SourceOut:
    db.flush()
    found = source_overviews(db, source_id=source_id)

    if not found:
        raise NotFound("This source does not exist.", code="source_not_found")

    return SourceOut.of(found[0])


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


def _versions(found: list[versions.FileVersion]) -> FileVersionsOut:
    return FileVersionsOut(items=[FileVersionOut.of(version) for version in found])


def _files_of(db: Session, match: ContentMatch) -> tuple[Entry | None, Entry | None]:
    if match.entry_id is not None and match.other_entry_id is not None:
        return db.get(Entry, match.entry_id), db.get(Entry, match.other_entry_id)

    return _file_with(db, match.content_id), _file_with(db, match.other_content_id)


def _file_with(db: Session, content_id: UUID) -> Entry | None:
    return db.scalars(
        select(Entry)
        .where(Entry.content_id == content_id, Entry.joined_into_id.is_(None))
        .order_by(Entry.presence.desc(), Entry.id)
        .limit(1)
    ).one_or_none()


def _after(list_name: str, cursor: str) -> UUID:
    """The id in a cursor of this list. One of another list is refused, as is anything unreadable."""
    name, last_id = decode_cursor(cursor, length=2)

    try:
        if name == list_name:
            return UUID(str(last_id))
    except ValueError:
        pass

    raise InvalidRequest("This page link is no longer valid. Open the list again.", code="invalid_cursor")
