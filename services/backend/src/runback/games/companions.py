"""Links from an image, PDF or other file to a recording or playthrough.

A link never makes the file evidence of what happened in the game: recaps use footage and owner notes only.
"""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.activity.models import Outcome
from runback.activity.service import OWNER, Actor
from runback.core.errors import Conflict, InvalidRequest, NotFound
from runback.core.names import natural_sort_key
from runback.games.changes import ChangeSet, save_event
from runback.games.decisions import Saved, live_game, recording_label, resolve_recording
from runback.games.link_targets import LinkTargetType, link_target
from runback.games.models import CompanionLink, Playthrough, Recording
from runback.games.playthroughs import get_playthrough
from runback.games.reading import game_refs, load_files, visible_recordings
from runback.games.refresh import lock_library
from runback.games.schemas_playthroughs import LinkCandidate
from runback.sources.models import Entry

MAX_LINK_CANDIDATES = 50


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

    outcome: Outcome = "rejected" if action == "companion.rejected" else "succeeded"

    return _save(db, link, entry, action, f"“{entry.name}” {text}.", changes, actor, outcome)


def _resolve(db: Session, target: LinkTarget) -> tuple[UUID, str]:
    if target.type == "game":
        game = live_game(db, target.id)
        return game.id, game.title

    if target.type == "playthrough":
        playthrough = get_playthrough(db, target.id)
        return playthrough.id, playthrough.title

    recording = resolve_recording(db, target.id)

    return recording.id, recording_label(db, recording)


def _save(
    db: Session,
    link: CompanionLink,
    entry: Entry,
    action: str,
    summary: str,
    changes: ChangeSet,
    actor: Actor,
    outcome: Outcome = "succeeded",
) -> Saved:
    target = link_target(db, link)
    event = save_event(
        db,
        actor=actor,
        action=action,
        target_type="companion_link",
        target_id=link.id,
        target_label=entry.name,
        summary=summary,
        changes=changes,
        outcome=outcome,
        facts={"linked_to": {"type": target[0], "id": str(target[1]), "name": target[2]}} if target else {},
    )

    return Saved(event.id)


def link_candidates(db: Session, entry_id: UUID, query: str | None) -> list[LinkCandidate]:
    """Where a file may belong: near it first, then the rest of its game; or whatever the words match."""
    rows = load_files(db, Entry.id == entry_id)

    if not rows:
        return []

    row = rows[0]
    games = game_refs(db)
    path = row.entry.relative_path
    playthroughs = {
        playthrough.id: playthrough
        for playthrough in db.scalars(select(Playthrough).where(Playthrough.removed_at.is_(None)))
    }
    ranked: list[tuple[int, LinkCandidate]] = []

    for item in visible_recordings(db, Recording.id.is_not(None)):
        file = item.versions[0].files[0] if item.versions[0].files else None
        same_game = (
            row.game_id is not None and item.game.game is not None and item.game.game.id == row.game_id
        )
        shared = _shared_folders(path, file.path) if file and file.source.id == row.source.id else 0
        reason = (
            f"{shared} folders in common" if shared > 1 else "Same game" if same_game else "Other recording"
        )
        ranked.append(
            (
                shared * 2 + same_game,
                LinkCandidate(
                    target_type="recording",
                    target_id=item.id,
                    title=item.title,
                    game_title=item.game.game.title if item.game.game else None,
                    path=file.path if file else None,
                    reason=reason,
                ),
            )
        )

        if item.playthrough is not None and item.playthrough.id in playthroughs:
            playthrough = playthroughs.pop(item.playthrough.id)
            game = games.get(playthrough.game_id)
            ranked.append(
                (
                    shared * 2 + same_game,
                    LinkCandidate(
                        target_type="playthrough",
                        target_id=playthrough.id,
                        title=playthrough.title,
                        game_title=game.title if game else None,
                        path=None,
                        reason=reason,
                    ),
                )
            )

    if query:
        words = query.casefold().split()
        ranked = [
            (rank, item)
            for rank, item in ranked
            if all(word in f"{item.title} {item.game_title} {item.path}".casefold() for word in words)
        ]
    else:
        ranked = [(rank, item) for rank, item in ranked if rank > 0]

    ranked.sort(key=lambda pair: (-pair[0], natural_sort_key(pair[1].path or pair[1].title)))

    return [item for _, item in ranked[:MAX_LINK_CANDIDATES]]


def _shared_folders(first: str, second: str) -> int:
    count = 0

    for left, right in zip(first.split("/")[:-1], second.split("/")[:-1], strict=False):
        if left != right:
            break

        count += 1

    return count
