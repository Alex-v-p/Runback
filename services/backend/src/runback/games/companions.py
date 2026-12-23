"""Links from an image, PDF or other file to a recording or playthrough.

A link never makes the file evidence of what happened in the game: recaps use footage and owner notes only.
"""

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.activity.service import OWNER, Actor
from runback.core.errors import Conflict, InvalidRequest, NotFound
from runback.games.changes import ChangeSet, save_event
from runback.games.decisions import Saved, live_game, recording_label, resolve_recording
from runback.games.models import CompanionLink, Game, Playthrough, Recording
from runback.games.playthroughs import get_playthrough
from runback.games.refresh import lock_library
from runback.sources.models import Entry

LinkTargetType = Literal["game", "playthrough", "recording"]


@dataclass(frozen=True)
class LinkTarget:
    type: LinkTargetType
    id: UUID


def add_link(db: Session, entry_id: UUID, target: LinkTarget, *, actor: Actor = OWNER) -> Saved:
    lock_library(db)
    entry = db.get(Entry, entry_id)

    if entry is None or entry.kind != "file":
        raise NotFound("This file is not in the library.", code="file_not_found")

    if entry.media_kind == "video":
        raise InvalidRequest("A video is a recording itself, so it needs no link.", code="is_recording")

    target_id, label = _resolve(db, target)
    column = getattr(CompanionLink, f"{target.type}_id")
    link = db.scalars(
        select(CompanionLink)
        .where(CompanionLink.entry_id == entry_id, column == target_id)
        .order_by(CompanionLink.id)
        .limit(1)
    ).one_or_none()
    changes = ChangeSet(db)

    if link is None:
        link = CompanionLink(entry_id=entry_id, origin="owner", state="accepted")
        setattr(link, f"{target.type}_id", target_id)
        changes.add(link)
    elif not changes.set(link, state="accepted", origin="owner"):
        raise Conflict("This file is linked there already.", code="already_linked")

    return _save(
        db, link, entry, "companion.linked", f"“{entry.name}” was linked to “{label}”.", changes, actor
    )


def decide_link(db: Session, link_id: UUID, *, accept: bool, actor: Actor = OWNER) -> Saved:
    """Accepts a suggestion, or refuses it or removes an accepted link. A refused one stays away."""
    lock_library(db)
    link = db.get(CompanionLink, link_id)

    if link is None:
        raise NotFound("This link does not exist.", code="link_not_found")

    entry = db.get_one(Entry, link.entry_id)
    was_accepted = link.state == "accepted"
    changes = ChangeSet(db)

    # An accepted suggestion keeps its origin, so it stays apart from what the owner linked.
    if not changes.set(link, state="accepted" if accept else "rejected"):
        raise Conflict("This was decided already.", code="already_decided")

    if accept:
        action, text = "companion.accepted", "is linked"
    elif was_accepted:
        action, text = "companion.removed", "is no longer linked"
    else:
        action, text = "companion.rejected", "does not belong there"

    return _save(db, link, entry, action, f"“{entry.name}” {text}.", changes, actor)


def _resolve(db: Session, target: LinkTarget) -> tuple[UUID, str]:
    if target.type == "game":
        game = live_game(db, target.id)
        return game.id, game.title

    if target.type == "playthrough":
        playthrough = get_playthrough(db, target.id)
        return playthrough.id, playthrough.title

    recording = resolve_recording(db, target.id)

    return recording.id, recording_label(db, recording)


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


def _save(
    db: Session,
    link: CompanionLink,
    entry: Entry,
    action: str,
    summary: str,
    changes: ChangeSet,
    actor: Actor,
) -> Saved:
    event = save_event(
        db,
        actor=actor,
        action=action,
        target_type="companion_link",
        target_id=link.id,
        target_label=entry.name,
        summary=summary,
        changes=changes,
    )

    return Saved(event.id)
