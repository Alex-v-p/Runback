"""New recordings, and the check-up list."""

from fastapi import APIRouter

from runback.activity.service import OWNER
from runback.core.db import DbSession
from runback.core.pagination import Page, PageCursor, PageLimit
from runback.games import checkup, reading
from runback.games.routes_shared import saved_out
from runback.games.schemas import RecordingItem, SavedOut
from runback.games.schemas_checkup import CheckUpKind, CheckUpPage, DismissIn

router = APIRouter(tags=["games"])


@router.get("/recordings/new")
def list_new_recordings(
    db: DbSession, cursor: PageCursor = None, limit: PageLimit = 50
) -> Page[RecordingItem]:
    """What the owner has not confirmed or dismissed yet."""
    items, next_cursor, total = reading.list_new_recordings(db, cursor=cursor, limit=limit)

    return Page(items=items, next_cursor=next_cursor, total=total)


@router.get("/check-up")
def list_check_up(
    db: DbSession,
    kind: CheckUpKind | None = None,
    dismissed: bool = False,
    cursor: PageCursor = None,
    limit: PageLimit = 50,
) -> CheckUpPage:
    """Open questions about games, copies and dates."""
    return checkup.list_open_questions(db, kind=kind, dismissed=dismissed, cursor=cursor, limit=limit)


@router.post("/check-up/dismiss")
def dismiss_check_up(db: DbSession, request: DismissIn) -> SavedOut:
    return saved_out(checkup.dismiss(db, request.keys, actor=OWNER))


@router.post("/check-up/bring-back")
def bring_check_up_back(db: DbSession, request: DismissIn) -> SavedOut:
    return saved_out(checkup.bring_back(db, request.keys, actor=OWNER))
