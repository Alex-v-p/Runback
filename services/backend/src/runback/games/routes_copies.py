"""Copies, and the versions of a recording."""

from uuid import UUID

from fastapi import APIRouter, status

from runback.activity.service import OWNER
from runback.core.db import DbSession
from runback.games import pairs, reading
from runback.games.routes_shared import saved_out
from runback.games.schemas import SavedOut
from runback.games.schemas_copies import AcceptPairsIn, AlignmentIn, CopySuggestionOut, IdsIn, JobStarted

router = APIRouter(tags=["games"])


@router.get("/copy-suggestions")
def list_copy_suggestions(db: DbSession, recording_id: UUID | None = None) -> list[CopySuggestionOut]:
    if recording_id is not None:
        return reading.get_recording(db, recording_id).copy_suggestions

    return reading.open_copy_suggestions(db)


@router.post("/copy-suggestions/accept")
def accept_copy_suggestions(db: DbSession, request: AcceptPairsIn) -> SavedOut:
    """Shows the files as versions of one recording, and checks their pictures in the background."""
    chosen = [pairs.AcceptedPair(pair.id, pair.playthrough_id) for pair in request.pairs]

    return saved_out(pairs.accept_pairs(db, chosen, actor=OWNER))


@router.post("/copy-suggestions/reject")
def reject_copy_suggestions(db: DbSession, request: IdsIn) -> SavedOut:
    return saved_out(pairs.reject_pairs(db, request.ids, actor=OWNER))


@router.post("/versions/{content_id}/separate")
def separate_version(db: DbSession, content_id: UUID) -> SavedOut:
    return saved_out(pairs.separate(db, content_id, actor=OWNER))


@router.post("/versions/{content_id}/alignment-check", status_code=status.HTTP_202_ACCEPTED)
def check_version_alignment(db: DbSession, content_id: UUID) -> JobStarted:
    return JobStarted(job_id=pairs.check_alignment(db, content_id, actor=OWNER))


@router.put("/versions/{content_id}/alignment")
def confirm_version_alignment(db: DbSession, content_id: UUID, request: AlignmentIn) -> SavedOut:
    """The owner confirms by hand that this version runs together with the original."""
    return saved_out(pairs.confirm_alignment(db, content_id, request.offset_ms, actor=OWNER))
