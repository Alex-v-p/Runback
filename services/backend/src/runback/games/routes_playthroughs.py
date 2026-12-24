"""Playthroughs, and links from other files."""

from uuid import UUID

from fastapi import APIRouter, status

from runback.activity.service import OWNER
from runback.core.db import DbSession
from runback.games import companions, playthroughs, reading
from runback.games.models import CompanionLink
from runback.games.routes_shared import Words, saved_out
from runback.games.schemas import DecisionIn, SavedOut
from runback.games.schemas_playthroughs import (
    AddRecordingsIn,
    CompanionOut,
    LinkCandidate,
    LinkIn,
    Organisation,
    OrganisationIn,
    PlaythroughDetail,
    PlaythroughItem,
)

router = APIRouter(tags=["games"])


@router.get("/games/{game_id}/playthroughs")
def list_game_playthroughs(db: DbSession, game_id: UUID) -> list[PlaythroughItem]:
    return reading.list_playthroughs(db, game_id)


@router.get("/games/{game_id}/organisation")
def get_game_organisation(db: DbSession, game_id: UUID) -> Organisation:
    return reading.get_organisation(db, game_id)


@router.put("/games/{game_id}/organisation")
def save_game_organisation(db: DbSession, game_id: UUID, request: OrganisationIn) -> SavedOut:
    """Saves all changes of the page together, as one entry in the history."""
    saved = playthroughs.save_organisation(
        db,
        game_id,
        revision=request.revision,
        playthroughs=[
            playthroughs.PlaythroughPlan(plan.id, plan.title, tuple(plan.recording_ids))
            for plan in request.playthroughs
        ],
        removed_ids=request.removed_ids,
        ungrouped_ids=request.ungrouped_ids,
        actor=OWNER,
    )

    return saved_out(saved)


@router.get("/playthroughs/{playthrough_id}")
def get_playthrough(db: DbSession, playthrough_id: UUID) -> PlaythroughDetail:
    return reading.get_playthrough_detail(db, playthrough_id)


@router.post("/playthroughs/{playthrough_id}/recordings")
def add_playthrough_recordings(db: DbSession, playthrough_id: UUID, request: AddRecordingsIn) -> SavedOut:
    return saved_out(
        playthroughs.add_to_playthrough(
            db, playthrough_id, request.recording_ids, move=request.move, actor=OWNER
        )
    )


@router.get("/files/{entry_id}/links")
def list_file_links(db: DbSession, entry_id: UUID) -> list[CompanionOut]:
    return reading.companions(db, CompanionLink.entry_id == entry_id)


@router.get("/files/{entry_id}/link-candidates")
def list_file_link_candidates(db: DbSession, entry_id: UUID, q: Words = None) -> list[LinkCandidate]:
    return companions.link_candidates(db, entry_id, q)


@router.post("/files/{entry_id}/links", status_code=status.HTTP_201_CREATED)
def add_file_link(db: DbSession, entry_id: UUID, request: LinkIn) -> SavedOut:
    target = companions.LinkTarget(request.target_type, request.target_id)

    return saved_out(companions.add_link(db, entry_id, target, actor=OWNER))


@router.post("/file-links/{link_id}/decision")
def decide_file_link(db: DbSession, link_id: UUID, request: DecisionIn) -> SavedOut:
    """Accepts a suggested link, or refuses it. Refusing also removes an accepted one."""
    return saved_out(companions.decide_link(db, link_id, accept=request.accept, actor=OWNER))
