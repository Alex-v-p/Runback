"""The owner's corrections, the names of games, and the review of new recordings."""

from uuid import UUID

from fastapi import APIRouter, status

from runback.activity.service import OWNER
from runback.core.db import DbSession
from runback.games import decisions, reading
from runback.games.routes_shared import saved_out
from runback.games.schemas import DecisionIn, SavedOut
from runback.games.schemas_rules import (
    AliasIn,
    CarryOverIn,
    CorrectionIn,
    CorrectionOut,
    CorrectionPreviewOut,
    GameChoiceIn,
    GameCount,
    MergeIn,
    RefusalIn,
    RenameIn,
    ReviewIn,
)
from runback.sources.models import Entry

router = APIRouter(tags=["games"])


@router.patch("/games/{game_id}")
def rename_game(db: DbSession, game_id: UUID, request: RenameIn) -> SavedOut:
    return saved_out(decisions.rename_game(db, game_id, request.title, actor=OWNER))


@router.post("/games/{game_id}/merge")
def merge_game(db: DbSession, game_id: UUID, request: MergeIn) -> SavedOut:
    """Makes this game part of another one."""
    return saved_out(decisions.merge_games(db, game_id, request.into_id, actor=OWNER))


@router.post("/games/{game_id}/aliases")
def add_game_alias(db: DbSession, game_id: UUID, request: AliasIn) -> SavedOut:
    return saved_out(decisions.add_alias(db, game_id, request.alias, actor=OWNER))


@router.post("/game-aliases/{alias_id}/decision")
def decide_game_alias(db: DbSession, alias_id: UUID, request: DecisionIn) -> SavedOut:
    """Refusing splits: folders with this spelling become a game of their own."""
    return saved_out(decisions.decide_alias(db, alias_id, accept=request.accept, actor=OWNER))


@router.get("/game-corrections")
def list_game_corrections(db: DbSession) -> list[CorrectionOut]:
    return reading.corrections(db)


@router.post("/game-corrections/preview")
def preview_game_correction(db: DbSession, request: CorrectionIn) -> CorrectionPreviewOut:
    """How many files a correction would change. Saves nothing."""
    preview = decisions.preview_correction(db, _target(request), _choice(request.game))
    games = reading.game_refs(db)
    counts = sorted(preview.current_games.items(), key=lambda item: -item[1])

    return CorrectionPreviewOut(
        covered_files=preview.covered_files,
        changed_files=preview.changed_files,
        kept_files=preview.kept_files,
        current_games=[
            GameCount(game=games.get(game_id) if game_id else None, files=files) for game_id, files in counts
        ],
        conflicting_recordings=preview.conflicting_recordings,
        left_playthroughs=preview.left_playthroughs,
        sample=[reading.file_ref(row) for row in reading.load_files(db, Entry.id.in_(preview.sample))],
    )


@router.post("/game-corrections", status_code=status.HTTP_201_CREATED)
def add_game_correction(db: DbSession, request: CorrectionIn) -> SavedOut:
    return saved_out(decisions.correct_game(db, _target(request), _choice(request.game), actor=OWNER))


@router.delete("/game-corrections/{correction_id}")
def remove_game_correction(db: DbSession, correction_id: UUID) -> SavedOut:
    return saved_out(decisions.remove_correction(db, correction_id, actor=OWNER))


@router.post("/game-corrections/{correction_id}/carry-over")
def carry_game_correction_over(db: DbSession, correction_id: UUID, request: CarryOverIn) -> SavedOut:
    """Repeats a correction for the present version of a file that changed."""
    return saved_out(decisions.carry_correction_over(db, correction_id, request.entry_id, actor=OWNER))


@router.post("/recordings/review")
def review_recordings(db: DbSession, request: ReviewIn) -> SavedOut:
    """Confirms or corrects new recordings, all of them or none."""
    items = [
        decisions.ReviewItem(item.recording_id, _choice(item.game) if item.game else None)
        for item in request.items
    ]

    return saved_out(decisions.review_recordings(db, items, actor=OWNER))


@router.post("/recordings/{recording_id}/refuse-game")
def refuse_recording_game(db: DbSession, recording_id: UUID, request: RefusalIn) -> SavedOut:
    """Says that a possible game is not the right one. It is not suggested for this recording again."""
    return saved_out(
        decisions.refuse_candidate(
            db, recording_id, game_id=request.game_id, title=request.title, actor=OWNER
        )
    )


def _choice(choice: GameChoiceIn) -> decisions.GameChoice:
    return decisions.GameChoice(game_id=choice.game_id, new_title=choice.new_title)


def _target(request: CorrectionIn) -> decisions.CorrectionTarget:
    return decisions.CorrectionTarget(
        request.scope, tuple(request.ids), pattern=request.pattern, source_id=request.source_id
    )
