"""Hiding files, replaced files, and pairs of files that may be the same."""

from uuid import UUID

from fastapi import APIRouter, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.core.db import DbSession
from runback.core.enums import ReviewState
from runback.core.errors import NotFound
from runback.core.pagination import Page, PageCursor, PageLimit, decode_list_cursor, encode_list_cursor
from runback.sources import comparison, hiding, matches, versions
from runback.sources.models import ContentMatch, Entry, MatchReason
from runback.sources.schemas_files import (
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
)
from runback.sources.schemas_scans import ScanJobOut
from runback.sources.service import announce_content_ready

router = APIRouter(tags=["sources"])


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
        [after_id] = decode_list_cursor("matches", cursor, [UUID])
        statement = statement.where(ContentMatch.id > after_id)

    found = db.scalars(statement.limit(limit + 1)).all()
    page = found[:limit]

    return Page(
        items=[MatchOut.of(match, *_files_of(db, match)) for match in page],
        next_cursor=encode_list_cursor("matches", [page[-1].id]) if len(found) > limit else None,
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
