"""Games, playthroughs, recordings and the questions the owner answers about them."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, status

from runback.activity.service import OWNER
from runback.core.db import DbSession
from runback.core.enums import MediaKind
from runback.core.pagination import Page, PageCursor, PageLimit
from runback.games import checkup, companions, decisions, pairs, playthroughs, reading
from runback.games.models import CompanionLink
from runback.games.schemas import (
    AcceptPairsIn,
    AddRecordingsIn,
    AliasIn,
    AlignmentIn,
    CarryOverIn,
    CheckUpKind,
    CheckUpPage,
    CompanionOut,
    CopySuggestionOut,
    CorrectionIn,
    CorrectionOut,
    CorrectionPreviewOut,
    DecisionIn,
    DismissIn,
    FileRef,
    GameChoiceIn,
    GameCount,
    GameDetail,
    GameList,
    IdsIn,
    JobStarted,
    LinkCandidate,
    LinkIn,
    MergeIn,
    Organisation,
    OrganisationIn,
    PlaythroughDetail,
    PlaythroughItem,
    RecordingDateIn,
    RecordingDetail,
    RecordingItem,
    RecordingTitleIn,
    RefusalIn,
    RenameIn,
    ReviewIn,
    SavedOut,
)
from runback.sources.models import Entry

router = APIRouter(tags=["games"])

Words = Annotated[str | None, Query(max_length=200)]
Year = Annotated[int | None, Query(ge=1900, le=2200)]


# ---------------------------------------------------------------- games


@router.get("/games")
def list_games(
    db: DbSession,
    q: Words = None,
    year: Year = None,
    source_id: UUID | None = None,
    sort: reading.GameSort = "title",
) -> GameList:
    """Every game with its files over all years and sources. Not paged: a library has tens of games."""
    return reading.list_games(db, query=q, year=year, source_id=source_id, sort=sort)


@router.get("/games/{game_id}")
def get_game(db: DbSession, game_id: UUID) -> GameDetail:
    return reading.get_game(db, game_id)


@router.get("/games/{game_id}/recordings")
def list_game_recordings(
    db: DbSession,
    game_id: UUID,
    year: Year = None,
    source_id: UUID | None = None,
    playthrough_id: UUID | None = None,
    sort: reading.RecordingSort = "oldest",
    cursor: PageCursor = None,
    limit: PageLimit = 50,
) -> Page[RecordingItem]:
    items, next_cursor, total = reading.list_recordings_of_game(
        db,
        game_id,
        year=year,
        source_id=source_id,
        playthrough_id=playthrough_id,
        sort=sort,
        cursor=cursor,
        limit=limit,
    )

    return Page(items=items, next_cursor=next_cursor, total=total)


@router.get("/games/{game_id}/files")
def list_game_files(
    db: DbSession,
    game_id: UUID,
    kind: MediaKind | None = None,
    year: Year = None,
    source_id: UUID | None = None,
    cursor: PageCursor = None,
    limit: PageLimit = 50,
) -> Page[FileRef]:
    items, next_cursor, total = reading.list_files_of_game(
        db, game_id, media_kind=kind, year=year, source_id=source_id, cursor=cursor, limit=limit
    )

    return Page(items=items, next_cursor=next_cursor, total=total)


@router.get("/games/{game_id}/possible-recordings")
def list_possible_game_recordings(
    db: DbSession, game_id: UUID, cursor: PageCursor = None, limit: PageLimit = 50
) -> Page[RecordingItem]:
    """Recordings without a game that may belong here. Answer with a correction or a refusal."""
    items, next_cursor, total = reading.list_possible_recordings(db, game_id, cursor=cursor, limit=limit)

    return Page(items=items, next_cursor=next_cursor, total=total)


@router.patch("/games/{game_id}")
def rename_game(db: DbSession, game_id: UUID, request: RenameIn) -> SavedOut:
    return _saved(decisions.rename_game(db, game_id, request.title, actor=OWNER))


@router.post("/games/{game_id}/merge")
def merge_game(db: DbSession, game_id: UUID, request: MergeIn) -> SavedOut:
    """Makes this game part of another one."""
    return _saved(decisions.merge_games(db, game_id, request.into_id, actor=OWNER))


@router.post("/games/{game_id}/aliases")
def add_game_alias(db: DbSession, game_id: UUID, request: AliasIn) -> SavedOut:
    return _saved(decisions.add_alias(db, game_id, request.alias, actor=OWNER))


@router.post("/game-aliases/{alias_id}/decision")
def decide_game_alias(db: DbSession, alias_id: UUID, request: DecisionIn) -> SavedOut:
    """Refusing splits: folders with this spelling become a game of their own."""
    return _saved(decisions.decide_alias(db, alias_id, accept=request.accept, actor=OWNER))


# ---------------------------------------------------------------- corrections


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
    return _saved(decisions.correct_game(db, _target(request), _choice(request.game), actor=OWNER))


@router.delete("/game-corrections/{correction_id}")
def remove_game_correction(db: DbSession, correction_id: UUID) -> SavedOut:
    return _saved(decisions.remove_correction(db, correction_id, actor=OWNER))


@router.post("/game-corrections/{correction_id}/carry-over")
def carry_game_correction_over(db: DbSession, correction_id: UUID, request: CarryOverIn) -> SavedOut:
    """Repeats a correction for the present version of a file that changed."""
    return _saved(decisions.carry_correction_over(db, correction_id, request.entry_id, actor=OWNER))


# ---------------------------------------------------------------- playthroughs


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

    return _saved(saved)


@router.get("/playthroughs/{playthrough_id}")
def get_playthrough(db: DbSession, playthrough_id: UUID) -> PlaythroughDetail:
    return reading.get_playthrough_detail(db, playthrough_id)


@router.post("/playthroughs/{playthrough_id}/recordings")
def add_playthrough_recordings(db: DbSession, playthrough_id: UUID, request: AddRecordingsIn) -> SavedOut:
    return _saved(
        playthroughs.add_to_playthrough(
            db, playthrough_id, request.recording_ids, move=request.move, actor=OWNER
        )
    )


# ---------------------------------------------------------------- recordings


@router.get("/recordings/without-game")
def list_recordings_without_game(
    db: DbSession, cursor: PageCursor = None, limit: PageLimit = 50
) -> Page[RecordingItem]:
    items, next_cursor, total = reading.list_recordings_without_game(db, cursor=cursor, limit=limit)

    return Page(items=items, next_cursor=next_cursor, total=total)


@router.get("/recordings/new")
def list_new_recordings(
    db: DbSession, cursor: PageCursor = None, limit: PageLimit = 50
) -> Page[RecordingItem]:
    """What the owner has not confirmed or dismissed yet."""
    items, next_cursor, total = reading.list_new_recordings(db, cursor=cursor, limit=limit)

    return Page(items=items, next_cursor=next_cursor, total=total)


@router.post("/recordings/review")
def review_recordings(db: DbSession, request: ReviewIn) -> SavedOut:
    """Confirms or corrects new recordings, all of them or none."""
    items = [
        decisions.ReviewItem(item.recording_id, _choice(item.game) if item.game else None)
        for item in request.items
    ]

    return _saved(decisions.review_recordings(db, items, actor=OWNER))


@router.get("/recordings/{recording_id}/meaning")
def get_recording_meaning(db: DbSession, recording_id: UUID) -> RecordingDetail:
    """Its game, date, versions, links and corrections, each with the reason."""
    return reading.get_recording(db, recording_id)


@router.post("/recordings/{recording_id}/refuse-game")
def refuse_recording_game(db: DbSession, recording_id: UUID, request: RefusalIn) -> SavedOut:
    """Says that a possible game is not the right one. It is not suggested for this recording again."""
    return _saved(
        decisions.refuse_candidate(
            db, recording_id, game_id=request.game_id, title=request.title, actor=OWNER
        )
    )


@router.put("/recordings/{recording_id}/date")
def set_recording_date(db: DbSession, recording_id: UUID, request: RecordingDateIn) -> SavedOut:
    return _saved(
        playthroughs.set_recording_date(
            db, recording_id, request.recorded_local, request.recorded_precision, actor=OWNER
        )
    )


@router.delete("/recordings/{recording_id}/date")
def clear_recording_date(db: DbSession, recording_id: UUID) -> SavedOut:
    """Goes back to the date that the names give."""
    return _saved(playthroughs.clear_recording_date(db, recording_id, actor=OWNER))


@router.put("/recordings/{recording_id}/title")
def rename_recording(db: DbSession, recording_id: UUID, request: RecordingTitleIn) -> SavedOut:
    return _saved(playthroughs.rename_recording(db, recording_id, request.title, actor=OWNER))


# ---------------------------------------------------------------- copies


@router.get("/copy-suggestions")
def list_copy_suggestions(db: DbSession, recording_id: UUID | None = None) -> list[CopySuggestionOut]:
    if recording_id is not None:
        return reading.get_recording(db, recording_id).copy_suggestions

    return reading.open_copy_suggestions(db)


@router.post("/copy-suggestions/accept")
def accept_copy_suggestions(db: DbSession, request: AcceptPairsIn) -> SavedOut:
    """Shows the files as versions of one recording, and checks their pictures in the background."""
    chosen = [pairs.AcceptedPair(pair.id, pair.playthrough_id) for pair in request.pairs]

    return _saved(pairs.accept_pairs(db, chosen, actor=OWNER))


@router.post("/copy-suggestions/reject")
def reject_copy_suggestions(db: DbSession, request: IdsIn) -> SavedOut:
    return _saved(pairs.reject_pairs(db, request.ids, actor=OWNER))


@router.post("/versions/{content_id}/separate")
def separate_version(db: DbSession, content_id: UUID) -> SavedOut:
    return _saved(pairs.separate(db, content_id, actor=OWNER))


@router.post("/versions/{content_id}/alignment-check", status_code=status.HTTP_202_ACCEPTED)
def check_version_alignment(db: DbSession, content_id: UUID) -> JobStarted:
    return JobStarted(job_id=pairs.check_alignment(db, content_id, actor=OWNER))


@router.put("/versions/{content_id}/alignment")
def confirm_version_alignment(db: DbSession, content_id: UUID, request: AlignmentIn) -> SavedOut:
    """The owner confirms by hand that this version runs together with the original."""
    return _saved(pairs.confirm_alignment(db, content_id, request.offset_ms, actor=OWNER))


# ---------------------------------------------------------------- links from other files


@router.get("/files/{entry_id}/links")
def list_file_links(db: DbSession, entry_id: UUID) -> list[CompanionOut]:
    return reading.companions(db, CompanionLink.entry_id == entry_id)


@router.get("/files/{entry_id}/link-candidates")
def list_file_link_candidates(db: DbSession, entry_id: UUID, q: Words = None) -> list[LinkCandidate]:
    return reading.link_candidates(db, entry_id, q)


@router.post("/files/{entry_id}/links", status_code=status.HTTP_201_CREATED)
def add_file_link(db: DbSession, entry_id: UUID, request: LinkIn) -> SavedOut:
    target = companions.LinkTarget(request.target_type, request.target_id)

    return _saved(companions.add_link(db, entry_id, target, actor=OWNER))


@router.post("/file-links/{link_id}/decision")
def decide_file_link(db: DbSession, link_id: UUID, request: DecisionIn) -> SavedOut:
    """Accepts a suggested link, or refuses it. Refusing also removes an accepted one."""
    return _saved(companions.decide_link(db, link_id, accept=request.accept, actor=OWNER))


# ---------------------------------------------------------------- check-up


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
    return _saved(checkup.dismiss(db, request.keys, actor=OWNER))


@router.post("/check-up/bring-back")
def bring_check_up_back(db: DbSession, request: DismissIn) -> SavedOut:
    return _saved(checkup.bring_back(db, request.keys, actor=OWNER))


# ---------------------------------------------------------------- helpers


def _saved(saved: decisions.Saved) -> SavedOut:
    return SavedOut(
        event_id=saved.event_id,
        game_id=saved.game_id,
        correction_ids=saved.rule_ids,
        changed_files=saved.changed_files,
        conflicting_recordings=saved.conflicting_recordings,
        left_playthroughs=saved.left_playthroughs,
    )


def _choice(choice: GameChoiceIn) -> decisions.GameChoice:
    return decisions.GameChoice(game_id=choice.game_id, new_title=choice.new_title)


def _target(request: CorrectionIn) -> decisions.CorrectionTarget:
    return decisions.CorrectionTarget(
        request.scope, tuple(request.ids), pattern=request.pattern, source_id=request.source_id
    )
