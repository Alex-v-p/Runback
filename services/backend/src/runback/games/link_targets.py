"""Where a link from another file leads now, after joins."""

from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.games.decisions import recording_label, resolve_recording
from runback.games.models import CompanionLink, Game, Playthrough, Recording

LinkTargetType = Literal["game", "playthrough", "recording"]


def link_target(db: Session, link: CompanionLink) -> tuple[LinkTargetType, UUID, str] | None:
    """Where the link leads now, after merges. None when that is gone."""
    if link.recording_id is not None:
        recording = resolve_recording(db, link.recording_id)
        return "recording", recording.id, recording_label(db, recording)

    if link.playthrough_id is not None:
        playthrough = db.get(Playthrough, link.playthrough_id)

        if playthrough is None or playthrough.removed_at is not None:
            return None

        return "playthrough", playthrough.id, playthrough.title

    game = db.get(Game, link.game_id) if link.game_id else None

    while game is not None and game.merged_into_id is not None:
        game = db.get(Game, game.merged_into_id)

    return None if game is None or game.removed_at is not None else ("game", game.id, game.title)


def merged_recording_ids(db: Session, recording_id: UUID) -> set[UUID]:
    """The recording and every one that was confirmed as a copy of it."""
    found = {recording_id}
    added = found

    while added:
        added = set(db.scalars(select(Recording.id).where(Recording.merged_into_id.in_(added)))) - found
        found = found | added

    return found
