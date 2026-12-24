"""The check-up list: every question about games, copies and dates that only the owner can answer.

Questions about files themselves (damaged endings, unreadable or changed files, possible moves) belong to
`media`, `documents` and `sources`, which know them; the screen shows those lists next to this one.
"""

from collections import defaultdict
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, aliased

from runback.activity.models import Mark
from runback.activity.service import OWNER, Actor
from runback.core.names import natural_sort_key
from runback.games.changes import ChangeSet, Part, save_event
from runback.games.decisions import Saved
from runback.games.models import (
    CopyCandidate,
    DismissedSuggestion,
    GameAlias,
    GameRule,
    Recording,
    Rendition,
)
from runback.games.reading import (
    SortKey,
    alias_out,
    copy_suggestions,
    corrections,
    game_refs,
    paginate,
    visible_recordings,
)
from runback.games.refresh import lock_library
from runback.games.schemas import RecordingItem
from runback.games.schemas_checkup import CheckUpItem, CheckUpKind, CheckUpPage
from runback.games.schemas_copies import CopySuggestionOut
from runback.games.schemas_rules import CorrectionOut
from runback.games.titlebook import SAME_NAME
from runback.sources.models import Entry, EntryContent

# The order of the groups: what blocks a game or a total first.
KIND_ORDER: tuple[CheckUpKind, ...] = (
    "game_conflict",
    "copies_disagree",
    "possible_copy",
    "unknown_game",
    "possible_alias",
    "uncertain_date",
    "correction_on_earlier_version",
    "correction_without_folder",
    "possible_excerpt",
)

IN_CHECK_UP: tuple[Mark, ...] = ("check-up",)


def list_open_questions(
    db: Session, *, kind: CheckUpKind | None, dismissed: bool, cursor: str | None, limit: int
) -> CheckUpPage:
    items = _all_questions(db)
    chosen = [item for item in items if item.dismissed == dismissed]
    counts: dict[CheckUpKind, int] = defaultdict(int)

    for item in chosen:
        counts[item.kind] += 1

    page, next_cursor, _ = paginate(
        [item for item in chosen if kind in (None, item.kind)],
        _order,
        name="check_up",
        cursor=cursor,
        limit=limit,
    )

    return CheckUpPage(
        items=page,
        next_cursor=next_cursor,
        counts=dict(counts),
        dismissed=sum(item.dismissed for item in items),
    )


def dismiss(db: Session, keys: Sequence[str], *, actor: Actor = OWNER) -> Saved:
    """ "Not now": the questions stay away until the owner brings them back."""
    return _decide(db, keys, away=True, actor=actor)


def bring_back(db: Session, keys: Sequence[str], *, actor: Actor = OWNER) -> Saved:
    return _decide(db, keys, away=False, actor=actor)


def _decide(db: Session, keys: Sequence[str], *, away: bool, actor: Actor) -> Saved:
    lock_library(db)
    # The key of a question tells little once its subject changed.
    titles = {item.key: item.title for item in _all_questions(db)}
    parts: list[Part] = []

    for key in dict.fromkeys(keys):
        row = db.get(DismissedSuggestion, key)
        changes = ChangeSet(db)

        if away and row is None:
            changes.add(DismissedSuggestion(key=key))
        elif not away and row is not None:
            changes.delete(row)

        text = "put away" if away else "brought back"
        kind = key.partition(":")[0]
        parts.append(
            Part(
                "check_up_question",
                key,
                titles.get(key),
                f"A check-up question was {text}.",
                changes,
                facts={"kind": kind},
                marks=IN_CHECK_UP,
            )
        )

    db.flush()
    event = save_event(
        db,
        actor=actor,
        action="check_up.dismissed" if away else "check_up.brought_back",
        target_type="library",
        target_id=None,
        target_label=None,
        summary=f"{len(parts)} check-up questions {'put away' if away else 'brought back'}.",
        parts=parts,
        marks=IN_CHECK_UP,
    )

    return Saved(event.id)


def _all_questions(db: Session) -> list[CheckUpItem]:
    dismissed = set(db.scalars(select(DismissedSuggestion.key)))
    recordings = visible_recordings(db, Recording.id.is_not(None))
    items = [
        *_recording_questions(recordings),
        *_copy_questions(copy_suggestions(db, CopyCandidate.state == "suggested")),
        *_alias_questions(db),
        *_correction_questions(db),
    ]

    return [item.model_copy(update={"dismissed": item.key in dismissed}) for item in items]


def _recording_questions(recordings: list[RecordingItem]) -> list[CheckUpItem]:
    items: list[CheckUpItem] = []

    for recording in recordings:

        def ask(kind: CheckUpKind, reason: str, asked: RecordingItem = recording) -> None:
            items.append(
                CheckUpItem(
                    key=f"{kind}:{asked.id}",
                    kind=kind,
                    title=asked.title,
                    reason=reason,
                    dismissed=False,
                    recording=asked,
                )
            )

        if recording.game.state == "conflict":
            ask("game_conflict", recording.game.reason)
        elif recording.game.game is None and recording.game.origin != "owner":
            ask("unknown_game", recording.game.reason)

        if any(version.alignment == "rejected" for version in recording.versions):
            ask("copies_disagree", "The pictures of its versions differ, so they count as two for now.")

        if recording.date.state == "conflict" and not recording.date.set_by_owner:
            ask("uncertain_date", "The dates in its name and folder do not agree.")

    return items


def _copy_questions(suggestions: list[CopySuggestionOut]) -> list[CheckUpItem]:
    """One question per copy, with every original it may be from."""
    by_copy: dict[tuple[str, UUID], list[CopySuggestionOut]] = defaultdict(list)

    for suggestion in suggestions:
        by_copy[(suggestion.relation, suggestion.copy_content_id)].append(suggestion)

    items: list[CheckUpItem] = []

    for (relation, content_id), found in by_copy.items():
        kind: CheckUpKind = "possible_copy" if relation == "same_timeline" else "possible_excerpt"
        items.append(
            CheckUpItem(
                key=f"{kind}:{content_id}",
                kind=kind,
                title=found[0].copy_files[0].name,
                reason=found[0].reason,
                dismissed=False,
                copies=found,
            )
        )

    return items


def _alias_questions(db: Session) -> list[CheckUpItem]:
    games = game_refs(db)
    items: list[CheckUpItem] = []

    for alias in db.scalars(select(GameAlias).where(GameAlias.state == "suggested")):
        game = games.get(alias.game_id)
        evidence = alias.evidence or {}

        # Names that differ in case or spaces are grouped already and shown with their game.
        if game is None or evidence.get("kind") == SAME_NAME:
            continue

        items.append(
            CheckUpItem(
                key=f"possible_alias:{alias.id}",
                kind="possible_alias",
                title=alias.alias,
                reason=evidence.get("reason", ""),
                dismissed=False,
                game=game,
                alias=alias_out(alias),
            )
        )

    return items


def _correction_questions(db: Session) -> list[CheckUpItem]:
    items: list[CheckUpItem] = []
    active = {correction.id: correction for correction in corrections(db)}

    for correction in active.values():
        if correction.scope == "folder" and not correction.applies:
            reason = "The folder of this correction is no longer found, so it does nothing now."
            items.append(_correction_item("correction_without_folder", correction, reason, None))

    for rule_id, entry_id in _corrections_on_earlier_versions(db):
        reason = "This file changed. Your correction is about the earlier version."
        items.append(_correction_item("correction_on_earlier_version", active[rule_id], reason, entry_id))

    return items


def _corrections_on_earlier_versions(db: Session) -> list[tuple[UUID, UUID]]:
    """(rule, entry): a file that has other bytes now than when the owner corrected its game."""
    judged = aliased(Rendition)
    rules_and_contents = (
        select(GameRule.id, GameRule.content_id)
        .where(GameRule.scope == "entry", GameRule.revoked_at.is_(None), GameRule.content_id.is_not(None))
        .union(
            select(GameRule.id, judged.content_id)
            .join(judged, judged.recording_id == GameRule.recording_id)
            .where(GameRule.scope == "recording", GameRule.revoked_at.is_(None))
        )
        .subquery()
    )
    rows = db.execute(
        select(rules_and_contents.c.id, Entry.id)
        .join(EntryContent, EntryContent.content_id == rules_and_contents.c.content_id)
        .join(Entry, Entry.id == EntryContent.entry_id)
        .where(
            Entry.presence == "present",
            Entry.hidden_at.is_(None),
            Entry.content_id.is_not(None),
            Entry.content_id != EntryContent.content_id,
        )
        .distinct()
    )

    # Not when the owner has judged the present version as well.
    settled = set(
        db.scalars(
            select(Entry.id)
            .outerjoin(Rendition, Rendition.content_id == Entry.content_id)
            .join(
                GameRule,
                ((GameRule.entry_id == Entry.id) & (GameRule.content_id == Entry.content_id))
                | (GameRule.recording_id == Rendition.recording_id),
            )
            .where(GameRule.revoked_at.is_(None))
        )
    )

    return [(rule_id, entry_id) for rule_id, entry_id in rows if entry_id not in settled]


def _correction_item(
    kind: CheckUpKind, correction: CorrectionOut, reason: str, entry_id: UUID | None
) -> CheckUpItem:
    return CheckUpItem(
        key=f"{kind}:{correction.id}:{entry_id}" if entry_id else f"{kind}:{correction.id}",
        kind=kind,
        title=correction.label,
        reason=reason,
        dismissed=False,
        correction=correction,
        entry_id=entry_id,
    )


def _order(item: CheckUpItem) -> SortKey:
    return KIND_ORDER.index(item.kind), natural_sort_key(item.title), item.key
