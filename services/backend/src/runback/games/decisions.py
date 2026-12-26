"""What the owner decides about games: corrections, titles, aliases, and reviewing new recordings."""

from collections import Counter, defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import batched
from typing import Any
from uuid import UUID

from sqlalchemy import Select, or_, select
from sqlalchemy.orm import Session

from runback.activity.models import Mark, Outcome
from runback.activity.service import Actor
from runback.core import clock
from runback.core.db import Json
from runback.core.enums import Answer
from runback.core.errors import Conflict, InvalidRequest, NotFound
from runback.core.ids import new_id
from runback.core.names import name_key
from runback.games.answers import answer_about_game
from runback.games.changes import OWN_PLACE, ChangeSet, Part, save_event
from runback.games.models import (
    CompanionLink,
    DismissedSuggestion,
    Game,
    GameAlias,
    GameAssignment,
    GameRule,
    NoGame,
    Playthrough,
    Recording,
    Rendition,
    RuleScope,
)
from runback.games.refresh import (
    RefreshResult,
    lock_library,
    matches_pattern,
    refresh_library,
    refused_game_key,
)
from runback.games.titlebook import TitleBook
from runback.sources.models import Entry, EntryContent, NewFile, Source

MAX_BULK_ITEMS = 500
MIN_PATTERN_LETTERS = 2
SAMPLE_SIZE = 20
NEW_FILES: tuple[Mark, ...] = ("new-files",)

# The playthrough of a recording that does not fit in it, and the other game that the recording has.
type Mismatch = tuple[UUID | None, UUID | None]


@dataclass(frozen=True)
class LeftPlaythroughs:
    """Recordings that a decision took out of their playthrough."""

    recording_ids: list[UUID] = field(default_factory=list)
    # To save with the event: those of which leaving is not in another change of the same decision.
    parts: list[Part] = field(default_factory=list)


@dataclass(frozen=True)
class GameChoice:
    """Exactly one: a game, the title of a new one, or neither for "not a game, or unknown"."""

    game_id: UUID | None = None
    new_title: str | None = None


@dataclass(frozen=True)
class CorrectionTarget:
    """What a correction covers. `ids` are entries for `entry` and `folder`, recordings for `recording`."""

    scope: RuleScope
    ids: tuple[UUID, ...] = ()
    pattern: str | None = None
    source_id: UUID | None = None


@dataclass(frozen=True)
class Saved:
    event_id: UUID
    game_id: UUID | None = None
    rule_ids: list[UUID] = field(default_factory=list)
    # Files that now have another game.
    changed_files: int = 0
    # Recordings whose files now fall under different games, so they have none until the owner decides.
    conflicting_recordings: list[UUID] = field(default_factory=list)
    # Recordings taken out of a playthrough of the game they had before.
    left_playthroughs: list[UUID] = field(default_factory=list)


@dataclass(frozen=True)
class CorrectionPreview:
    covered_files: int
    changed_files: int
    # Covered files that keep their game because a closer correction wins.
    kept_files: int
    # The games that covered files have now, with their number.
    current_games: dict[UUID | None, int]
    conflicting_recordings: int
    left_playthroughs: int
    sample: list[UUID]


# ---------------------------------------------------------------- corrections


def correct_game(db: Session, target: CorrectionTarget, choice: GameChoice, *, actor: Actor) -> Saved:
    refresh_before_decision(db)
    shared = ChangeSet(db)
    game = _chosen_game(db, choice, shared)
    title = game.title if game else None
    parts: list[Part] = []

    for rule, target_type, target_id, label in _new_rules(db, target, game):
        changes = ChangeSet(db)
        rule.answer = _answer_of(db, rule, game)
        marks = NEW_FILES if _is_about_new_file(db, rule) else ()
        changes.add(rule)

        if rule.recording_id is not None:
            changes.set(_get(db, Recording, rule.recording_id), reviewed_at=clock.now())

        summary = f"“{label}” is now {f'“{title}”' if title else 'without a game'}."
        parts.append(
            Part(target_type, target_id, label, summary, changes, facts=_rule_facts(rule), marks=marks)
        )

    result, left = refresh_and_regroup(db, shared)
    parts = [_with_earlier_games(db, part, result, target.scope) for part in parts]
    rule_ids = [UUID(change.row_id) for part in parts for change in part.changes.fields if _is_rule(change)]

    event = save_event(
        db,
        actor=actor,
        action="game.corrected",
        target_type="game",
        target_id=game.id if game else None,
        target_label=title,
        summary=f"Game corrected for {len(parts)} items: {title or 'no game'}."
        if len(parts) > 1
        else parts[0].summary,
        changes=shared,
        parts=[*parts, *left.parts],
    )

    return Saved(
        event.id,
        game_id=game.id if game else None,
        rule_ids=rule_ids,
        changed_files=_count_files(db, result),
        conflicting_recordings=result.new_conflicts,
        left_playthroughs=left.recording_ids,
    )


def preview_correction(db: Session, target: CorrectionTarget, choice: GameChoice) -> CorrectionPreview:
    """What `correct_game` would change. Does it in a savepoint and takes it back."""
    lock_library(db)
    refresh_library(db)
    games_now = dict(db.execute(select(GameAssignment.entry_id, GameAssignment.game_id)).all())

    attempt = db.begin_nested()

    try:
        shared = ChangeSet(db)
        game = _chosen_game(db, choice, shared)
        rules = [rule for rule, *_ in _new_rules(db, target, game)]
        db.add_all(rules)
        result, left = refresh_and_regroup(db, shared)
        rule_ids = {rule.id for rule in rules}
        assigned = dict(
            db.execute(
                select(GameAssignment.entry_id, GameAssignment.rule_id)
                .join(Entry, Entry.id == GameAssignment.entry_id)
                .where(Entry.kind == "file")
            ).all()
        )
        covered = covered_files(db, target)
        changed = sorted(covered & {entry_id for entry_id in result.entries if entry_id in assigned})
        kept = [entry_id for entry_id in covered if assigned.get(entry_id) not in rule_ids]
        conflicts = len(result.new_conflicts)
    finally:
        attempt.rollback()
        db.expire_all()

    current: dict[UUID | None, int] = {}

    for entry_id in covered:
        game_id = games_now.get(entry_id)
        current[game_id] = current.get(game_id, 0) + 1

    return CorrectionPreview(
        covered_files=len(covered),
        changed_files=len(changed),
        kept_files=len(kept),
        current_games=current,
        conflicting_recordings=conflicts,
        left_playthroughs=len(left.recording_ids),
        sample=changed[:SAMPLE_SIZE],
    )


def remove_correction(db: Session, rule_id: UUID, *, actor: Actor) -> Saved:
    """The next closest correction applies again, or else the suggestion."""
    refresh_before_decision(db)
    rule = _get(db, GameRule, rule_id)

    if rule.revoked_at is not None:
        raise Conflict("This correction was removed already.", code="correction_removed")

    changes = ChangeSet(db)
    changes.deactivate(rule)
    result, left = refresh_and_regroup(db, changes)
    label = rule_label(db, rule)
    event = save_event(
        db,
        actor=actor,
        action="game.correction_removed",
        target_type="game_rule",
        target_id=rule.id,
        target_label=label,
        summary=f"The correction for “{label}” was removed.",
        changes=changes,
        parts=left.parts,
    )

    return Saved(
        event.id,
        changed_files=_count_files(db, result),
        conflicting_recordings=result.new_conflicts,
        left_playthroughs=left.recording_ids,
    )


def carry_correction_over(db: Session, rule_id: UUID, entry_id: UUID, *, actor: Actor) -> Saved:
    """The owner says that a correction on an earlier version of a file also holds for the present one."""
    rule = _get(db, GameRule, rule_id)
    entry = _get(db, Entry, entry_id)
    earlier = set(db.scalars(select(EntryContent.content_id).where(EntryContent.entry_id == entry_id)))
    judged = {rule.content_id} if rule.scope == "entry" else _contents_of(db, rule.recording_id)

    if rule.revoked_at is not None or not earlier & judged or entry.content_id in judged:
        raise Conflict("This correction is not about an earlier version of this file.", code="not_earlier")

    choice = GameChoice(game_id=TitleBook(db).final_id(rule.game_id))
    recording_id = db.scalar(select(Rendition.recording_id).where(Rendition.content_id == entry.content_id))

    if rule.scope == "entry" or recording_id is None:
        return correct_game(db, CorrectionTarget("entry", (entry.id,)), choice, actor=actor)

    return correct_game(db, CorrectionTarget("recording", (recording_id,)), choice, actor=actor)


def refuse_candidate(
    db: Session, recording_id: UUID, *, game_id: UUID | None, title: str, actor: Actor
) -> Saved:
    """ "This is not that game", for a game that was only a possibility. It is not suggested again."""
    lock_library(db)
    recording = resolve_recording(db, recording_id)
    changes = ChangeSet(db)
    key = refused_game_key(recording.id, game_id, title)

    if db.get(DismissedSuggestion, key) is None:
        changes.add(DismissedSuggestion(key=key))

    refresh_library(db)
    label = recording_label(db, recording)
    event = save_event(
        db,
        actor=actor,
        action="game.suggestion_rejected",
        target_type="recording",
        target_id=recording.id,
        target_label=label,
        summary=f"“{label}” is not “{title}”.",
        changes=changes,
        outcome="rejected",
        facts={"refused_game": {"id": None if game_id is None else str(game_id), "name": title}},
        marks=NEW_FILES if _is_new(db, recording) else (),
    )

    return Saved(event.id)


# ---------------------------------------------------------------- new recordings


@dataclass(frozen=True)
class ReviewItem:
    recording_id: UUID
    # None confirms what is suggested now, or only takes the recording off the list of new ones.
    choice: GameChoice | None = None


def review_recordings(db: Session, items: Sequence[ReviewItem], *, actor: Actor) -> Saved:
    refresh_before_decision(db)
    _check_bulk(items)
    shared = ChangeSet(db)
    made: dict[str, Game] = {}
    parts: list[Part] = []
    now = clock.now()

    for item in items:
        recording = resolve_recording(db, item.recording_id)
        changes = ChangeSet(db)
        label = recording_label(db, recording)
        summary = f"“{label}” was reviewed."
        facts: Json = {}
        confirms = item.choice is None and recording.game_origin == "suggested"

        if item.choice is not None or confirms:
            if item.choice is None:
                game = _get(db, Game, recording.game_id) if recording.game_id else None
            elif item.choice.new_title in made:
                game = made[item.choice.new_title]
            else:
                game = _chosen_game(db, item.choice, shared)

                if item.choice.new_title is not None and game is not None:
                    made[item.choice.new_title] = game

            rule = GameRule(
                scope="recording",
                recording_id=recording.id,
                game_id=game.id if game else None,
                no_game=None if game else "not_a_game",
            )
            rule.answer = _answer_of(db, rule, game)
            facts = _rule_facts(rule)
            changes.add(rule)
            title = f"“{game.title}”" if game else "without a game"
            summary = f"“{label}” is {title}, {'confirmed' if confirms else 'corrected'}."

        changes.set(recording, reviewed_at=now)
        # Whatever a check made of it: this is the list of new recordings.
        parts.append(
            Part("recording", recording.id, label, summary, changes, facts=facts, marks=("new-files",))
        )

    result, left = refresh_and_regroup(db, shared)
    parts = [_with_earlier_games(db, part, result, "recording") for part in parts]
    event = save_event(
        db,
        actor=actor,
        action="recordings.reviewed",
        target_type="library",
        target_id=None,
        target_label=None,
        summary=f"{len(parts)} new recordings reviewed.",
        changes=shared,
        marks=NEW_FILES,
        parts=[*parts, *left.parts],
    )

    return Saved(
        event.id,
        changed_files=_count_files(db, result),
        conflicting_recordings=result.new_conflicts,
        left_playthroughs=left.recording_ids,
    )


# ---------------------------------------------------------------- titles and aliases


def rename_game(db: Session, game_id: UUID, title: str, *, actor: Actor) -> Saved:
    lock_library(db)
    game = live_game(db, game_id)
    title = _clean_title(title)
    old_title = game.title
    _refuse_title_in_use(TitleBook(db), title, except_for=game)

    changes = ChangeSet(db)

    if changes.set(game, title=title):
        changes.set(game, origin="owner")
        # Folders keep their names, so the old title must still lead here.
        _accept_alias(db, game, old_title, changes)

    refresh_library(db)
    event = save_event(
        db,
        actor=actor,
        action="game.renamed",
        target_type="game",
        target_id=game.id,
        target_label=title,
        summary=f"“{old_title}” is now called “{title}”.",
        changes=changes,
    )

    return Saved(event.id, game_id=game.id)


def merge_games(db: Session, game_id: UUID, into_id: UUID, *, actor: Actor) -> Saved:
    lock_library(db)
    game = live_game(db, game_id)
    target = live_game(db, into_id)

    if game is target:
        raise InvalidRequest("Choose two different games.", code="same_game")

    changes = ChangeSet(db)
    _merge(db, game, target, changes)
    result = refresh_library(db)
    event = save_event(
        db,
        actor=actor,
        action="game.merged",
        target_type="game",
        target_id=game.id,
        target_label=game.title,
        summary=f"“{game.title}” is now part of “{target.title}”.",
        changes=changes,
    )

    return Saved(event.id, game_id=target.id, changed_files=_count_files(db, result))


def add_alias(db: Session, game_id: UUID, alias: str, *, actor: Actor) -> Saved:
    refresh_before_decision(db)
    game = live_game(db, game_id)
    alias = _clean_title(alias)
    found = TitleBook(db).find(alias)

    if found is not None and found is not game:
        raise Conflict(f"This name already leads to “{found.title}”.", code="alias_in_use")

    changes = ChangeSet(db)
    _accept_alias(db, game, alias, changes)

    return _save_alias_change(
        db,
        game,
        changes,
        "game.alias_added",
        f"“{alias}” now also means “{game.title}”.",
        actor,
        alias=alias,
    )


def decide_alias(db: Session, alias_id: UUID, *, accept: bool, actor: Actor) -> Saved:
    """Accepting brings both names together. Rejecting keeps them two games, and is remembered."""
    refresh_before_decision(db)
    alias = _get(db, GameAlias, alias_id)
    game = TitleBook(db).final(alias.game_id)

    if game is None:
        raise NotFound("This game does not exist any more.", code="game_not_found")

    changes = ChangeSet(db)
    changes.set(alias, state="accepted" if accept else "rejected", origin="owner")

    if accept:
        other = next((item for item in TitleBook(db).live_games() if item.title == alias.alias), None)

        if other is not None and other is not game:
            _merge(db, other, game, changes)

        summary = f"“{alias.alias}” is the same game as “{game.title}”."
        return _save_alias_change(db, game, changes, "game.alias_accepted", summary, actor, alias=alias.alias)

    summary = f"“{alias.alias}” is another game than “{game.title}”."

    return _save_alias_change(
        db, game, changes, "game.alias_rejected", summary, actor, outcome="rejected", alias=alias.alias
    )


def _save_alias_change(
    db: Session,
    game: Game,
    changes: ChangeSet,
    action: str,
    summary: str,
    actor: Actor,
    *,
    alias: str,
    outcome: Outcome = "succeeded",
) -> Saved:
    result, left = refresh_and_regroup(db, changes)

    # A refused spelling gets a game of its own. Undo has to take that one away again.
    for new_game in result.new_games:
        changes.note_added(new_game)

    event = save_event(
        db,
        actor=actor,
        action=action,
        target_type="game",
        target_id=game.id,
        target_label=game.title,
        summary=summary,
        changes=changes,
        parts=left.parts,
        outcome=outcome,
        facts={"alias": alias},
    )

    return Saved(
        event.id,
        game_id=game.id,
        changed_files=_count_files(db, result),
        left_playthroughs=left.recording_ids,
    )


# ---------------------------------------------------------------- shared with the other owner actions


def live_game(db: Session, game_id: UUID) -> Game:
    """The game, or the one it was merged into."""
    game = TitleBook(db).final(game_id)

    if game is None:
        raise NotFound("This game does not exist.", code="game_not_found")

    return game


def resolve_recording(db: Session, recording_id: UUID) -> Recording:
    """The recording, or the one it became a copy of. Old links keep working."""
    recording = db.get(Recording, recording_id)

    while recording is not None and recording.merged_into_id is not None:
        recording = db.get(Recording, recording.merged_into_id)

    if recording is None:
        raise NotFound("This recording does not exist.", code="recording_not_found")

    return recording


def recording_label(db: Session, recording: Recording) -> str:
    """Its title, or the name of its original file."""
    if recording.title:
        return recording.title

    name = db.scalar(
        select(Entry.name)
        .join(Rendition, Rendition.content_id == Entry.content_id)
        .where(Rendition.recording_id == recording.id)
        .order_by(Rendition.role != "original", Entry.presence != "present", Entry.id)
        .limit(1)
    )

    return name or "Recording"


def rule_label(db: Session, rule: GameRule) -> str:
    if rule.pattern is not None:
        return rule.pattern

    if rule.recording_id is not None:
        return recording_label(db, _get(db, Recording, rule.recording_id))

    entry = db.get(Entry, rule.entry_id) if rule.entry_id else None

    return entry.name if entry else "File"


def _new_rules(
    db: Session, target: CorrectionTarget, game: Game | None
) -> list[tuple[GameRule, str, UUID, str]]:
    """The rules with the type, id and name of what each is about."""
    game_id = game.id if game else None
    # The page has no other answer without a game yet.
    no_game: NoGame | None = None if game else "not_a_game"

    if target.scope == "pattern":
        pattern = (target.pattern or "").strip()

        if len([character for character in pattern if character.isalnum()]) < MIN_PATTERN_LETTERS:
            raise InvalidRequest(
                "Use at least two letters or digits in the pattern.", code="pattern_too_short"
            )

        if target.source_id is not None:
            _get(db, Source, target.source_id)

        rule = GameRule(
            id=new_id(),
            scope="pattern",
            pattern=pattern,
            match=None if "*" in pattern or "?" in pattern else "contains",
            source_id=target.source_id,
            game_id=game_id,
            no_game=no_game,
        )
        # Not the pattern as the id: the history refuses ids that look like a credential.
        return [(rule, "game_rule", rule.id, pattern)]

    _check_bulk(target.ids)
    rules: list[tuple[GameRule, str, UUID, str]] = []

    for item_id in dict.fromkeys(target.ids):
        if target.scope == "recording":
            recording = resolve_recording(db, item_id)
            rule = GameRule(scope="recording", recording_id=recording.id, game_id=game_id, no_game=no_game)
            rules.append((rule, "recording", recording.id, recording_label(db, recording)))
            continue

        entry = _get(db, Entry, item_id)
        wanted_kind = "directory" if target.scope == "folder" else "file"

        if entry.kind != wanted_kind:
            raise InvalidRequest(f"“{entry.name}” is not a {target.scope}.", code="wrong_scope")

        rule = GameRule(
            scope=target.scope,
            source_id=entry.source_id,
            entry_id=entry.id,
            content_id=entry.content_id,
            game_id=game_id,
            no_game=no_game,
        )
        rules.append((rule, "entry", entry.id, entry.name))

    return rules


def covered_files(db: Session, target: CorrectionTarget) -> set[UUID]:
    """The files a correction is about, whether or not a closer one wins."""
    files = select(Entry.id).where(Entry.kind == "file", Entry.presence == "present")

    if target.scope == "entry":
        return set(db.scalars(files.where(Entry.id.in_(target.ids))))

    if target.scope == "recording":
        recording_ids = [resolve_recording(db, item_id).id for item_id in target.ids]
        contents = select(Rendition.content_id).where(Rendition.recording_id.in_(recording_ids))
        return set(db.scalars(files.where(Entry.content_id.in_(contents))))

    if target.scope == "folder":
        covered: set[UUID] = set()

        for folder in db.scalars(select(Entry).where(Entry.id.in_(target.ids))):
            inside = files.where(Entry.source_id == folder.source_id)

            # The folder of a whole source has an empty path.
            if folder.relative_path:
                inside = inside.where(
                    Entry.relative_path.startswith(f"{folder.relative_path}/", autoescape=True)
                )

            covered |= set(db.scalars(inside))

        return covered

    names = db.execute(select(Entry.id, Entry.name, Entry.source_id).where(Entry.id.in_(files)))

    return {
        entry_id
        for entry_id, name, source_id in names
        if target.source_id in (None, source_id) and matches_pattern(name, target.pattern or "")
    }


def _answer_of(db: Session, rule: GameRule, game: Game | None) -> Answer:
    """Call it before the rule is saved: it compares with what counted until now."""
    if rule.scope == "recording":
        recording = _get(db, Recording, rule.recording_id)

        return answer_about_game(
            game,
            current_game_id=recording.game_id,
            current_origin=recording.game_origin,
            evidence=recording.game_evidence,
        )

    if rule.scope == "entry":
        assignment = db.get(GameAssignment, rule.entry_id)

        return answer_about_game(
            game,
            current_game_id=assignment.game_id if assignment else None,
            current_origin=assignment.origin if assignment else None,
            evidence=assignment.evidence if assignment else None,
        )

    # For a folder or a name it is a rule, also for files that come later.
    return "chosen"


def _rule_facts(rule: GameRule) -> Json:
    return {"scope": rule.scope, "answer": rule.answer, "no_game": rule.no_game}


def _is_about_new_file(db: Session, rule: GameRule) -> bool:
    if rule.recording_id is not None:
        return _is_new(db, _get(db, Recording, rule.recording_id))

    if rule.scope != "entry":
        return False

    return db.scalar(_open_new_files().where(NewFile.entry_id == rule.entry_id).limit(1)) is not None


def _is_new(db: Session, recording: Recording) -> bool:
    contents = select(Rendition.content_id).where(Rendition.recording_id == recording.id)

    return db.scalar(_open_new_files().where(NewFile.content_id.in_(contents)).limit(1)) is not None


def _open_new_files() -> Select[UUID]:
    return select(NewFile.id).where(NewFile.answered_at.is_(None))


def _with_earlier_games(db: Session, part: Part, result: RefreshResult, scope: RuleScope) -> Part:
    """Adds which game the recording or files had before. The rule alone does not tell afterwards."""
    if scope == "recording":
        moved = {UUID(str(part.target_id)): result.recordings.get(UUID(str(part.target_id)))}
    elif scope == "entry":
        moved = {UUID(str(part.target_id)): result.entries.get(UUID(str(part.target_id)))}
    else:
        rule_ids = {UUID(change.row_id) for change in part.changes.fields if _is_rule(change)}
        covered = db.scalars(select(GameAssignment.entry_id).where(GameAssignment.rule_id.in_(rule_ids)))
        files = select(Entry.id).where(Entry.id.in_(covered.all()), Entry.kind == "file").order_by(Entry.id)
        moved = {entry_id: result.entries.get(entry_id) for entry_id in db.scalars(files)}

    changed = {item_id: games for item_id, games in moved.items() if games is not None}
    earlier_ids = sorted({before for before, _ in changed.values() if before is not None})
    titles = dict(db.execute(select(Game.id, Game.title).where(Game.id.in_(earlier_ids))).all())
    counts = Counter(before for before, _ in changed.values())
    facts: Json = {
        "changed": len(changed),
        "earlier_games": [
            {
                "id": None if game_id is None else str(game_id),
                "name": titles.get(game_id) if game_id else None,
                "count": count,
            }
            for game_id, count in counts.most_common()
        ],
    }

    if scope in ("folder", "pattern"):
        # Per file, for the list below the line. The first ones only: the size of an event is limited.
        facts["earlier_game_of_files"] = {
            str(entry_id): None if before is None else str(before)
            for entry_id, (before, _) in list(changed.items())[:MAX_BULK_ITEMS]
        }

    return replace(part, facts={**part.facts, **facts}, earlier_game_ids=tuple(earlier_ids))


def _chosen_game(db: Session, choice: GameChoice, changes: ChangeSet) -> Game | None:
    if choice.game_id is not None:
        return live_game(db, choice.game_id)

    if choice.new_title is None:
        return None

    title = _clean_title(choice.new_title)
    _refuse_title_in_use(TitleBook(db), title)
    game = Game(title=title, title_key=name_key(title), origin="owner")
    changes.add(game)

    return game


def _refuse_title_in_use(titles: TitleBook, title: str, except_for: Game | None = None) -> None:
    found = titles.find(title)

    if found is not None and found is not except_for:
        raise Conflict(
            f"There is already a game called “{found.title}”. Choose that one, or use another name.",
            code="game_title_in_use",
        )


def _clean_title(title: str) -> str:
    cleaned = " ".join(title.split())

    if not cleaned:
        raise InvalidRequest("Enter a name.", code="empty_title")

    return cleaned


def _accept_alias(db: Session, game: Game, text: str, changes: ChangeSet) -> None:
    alias = db.scalars(
        select(GameAlias).where(GameAlias.game_id == game.id, GameAlias.alias == text).limit(1)
    ).one_or_none()

    if alias is not None:
        changes.set(alias, state="accepted", origin="owner")
    elif text != game.title:
        changes.add(
            GameAlias(game_id=game.id, alias=text, alias_key=name_key(text), origin="owner", state="accepted")
        )


def _merge(db: Session, game: Game, target: Game, changes: ChangeSet) -> None:
    """Titles, aliases and corrections of `game` lead to `target` from now on; its rows stay for undo."""
    changes.set(game, merged_into_id=target.id)

    for playthrough in db.scalars(select(Playthrough).where(Playthrough.game_id == game.id)):
        changes.set(playthrough, game_id=target.id)

    for link in db.scalars(select(CompanionLink).where(CompanionLink.game_id == game.id)):
        changes.set(link, game_id=target.id)


def refresh_before_decision(db: Session) -> set[Mismatch]:
    """Takes in what changed on disk first, so that the next refresh only shows what the decision changes.

    Otherwise a renamed folder that no refresh has seen yet would count as part of the decision. Returns
    the mismatches that were there already, for decisions that give a place to another recording.
    """
    refresh_library(db)
    found = db.scalars(_misplaced().where(Playthrough.removed_at.is_(None)))

    return {(recording.playthrough_id, recording.game_id) for recording in found}


def refresh_and_regroup(
    db: Session, changes: ChangeSet, parts: Sequence[Part] = (), *, known: Collection[Mismatch] = ()
) -> tuple[RefreshResult, LeftPlaythroughs]:
    """A recording that this decision gave another game leaves the playthrough the owner had put it in.

    Save the parts of the result with the event. `known`: mismatches from before the decision.
    """
    result = refresh_library(db)
    change_sets = [changes, *(part.changes for part in parts)]
    placed = {recording_id for change_set in change_sets for recording_id in _placed_recordings(change_set)}
    misplaced = _wrongly_placed(db, result.recordings.keys() | placed, known=known)
    left = _leave_playthroughs(db, misplaced, change_sets)
    followed_folder = dict(result.followed_folder)
    left_suggestions = {
        recording_id: playthrough_id
        for recording_id, playthrough_id in result.left_suggestions.items()
        if recording_id not in placed
    }

    if left.recording_ids:
        # They may belong to a run folder of their new game.
        again = refresh_library(db)
        followed_folder = again.followed_folder | followed_folder
        left_suggestions = again.left_suggestions | left_suggestions

    left.parts.extend(_changed_suggestions(db, followed_folder, left_suggestions))

    return result, left


def _changed_suggestions(
    db: Session, followed_folder: Mapping[UUID, UUID], left_suggestions: Mapping[UUID, UUID]
) -> list[Part]:
    """What the decision did to suggested playthroughs: which followed their folder to another game, and
    which lost recordings. Undo needs both, to bring them back and to tell whether they are.
    """
    members_of: dict[UUID, list[UUID]] = defaultdict(list)
    parts: list[Part] = []

    for recording_id, playthrough_id in left_suggestions.items():
        if db.get_one(Recording, recording_id).playthrough_id != playthrough_id:
            members_of[playthrough_id].append(recording_id)

    for playthrough_id, earlier_game_id in sorted(followed_folder.items()):
        playthrough = db.get_one(Playthrough, playthrough_id)

        if playthrough.game_id == earlier_game_id:
            continue

        changes = ChangeSet(db)
        changes.note_game(playthrough, earlier_game_id)
        summary = (
            f"“{playthrough.title}” followed its folder to “{_get(db, Game, playthrough.game_id).title}”."
        )
        parts.append(Part("playthrough", playthrough.id, playthrough.title, summary, changes))

    for playthrough_id, recording_ids in sorted(members_of.items()):
        playthrough = db.get_one(Playthrough, playthrough_id)

        # In groups, because the size of one history event is limited.
        for some in batched(sorted(recording_ids), MAX_BULK_ITEMS, strict=False):
            changes = ChangeSet(db)
            changes.note_members(playthrough, some)
            only = recording_label(db, db.get_one(Recording, some[0]))
            what = f"“{only}”" if len(some) == 1 else f"{len(some)} recordings"
            summary = f"{what} left “{playthrough.title}”."
            parts.append(Part("playthrough", playthrough.id, playthrough.title, summary, changes))

    return parts


def _wrongly_placed(
    db: Session, recording_ids: Collection[UUID], *, known: Collection[Mismatch] = ()
) -> list[Recording]:
    """Of these recordings: those that the owner put in a playthrough of another game, or in one that was
    taken apart. Without those that have a `known` mismatch.

    Only ask for what a decision affected. A renamed folder gives recordings another game as well, and
    then the owner's grouping stays until the owner decides about the games.
    """
    found = db.scalars(_misplaced().where(Recording.id.in_(recording_ids)))

    return [recording for recording in found if (recording.playthrough_id, recording.game_id) not in known]


def _misplaced() -> Select[Recording]:
    return (
        select(Recording)
        .join(Playthrough, Playthrough.id == Recording.playthrough_id)
        .where(
            Recording.playthrough_origin == "owner",
            Recording.merged_into_id.is_(None),
            # A recording without a game stays: the owner is still deciding.
            or_(Playthrough.removed_at.is_not(None), Playthrough.game_id != Recording.game_id),
        )
        .order_by(Recording.id)
    )


def _leave_playthroughs(
    db: Session, recordings: Sequence[Recording], change_sets: Sequence[ChangeSet] = ()
) -> LeftPlaythroughs:
    """One part per recording: together they can be more than one history event may hold. A playthrough of
    the owner that is empty now goes as well, and undo brings it back.

    When one of the change sets placed the recording, leaving is saved there. Undo compares each event with
    the present values, so two events of one decision should not change the same field.
    """
    left = LeftPlaythroughs()
    left_behind: dict[UUID, Playthrough] = {}

    for recording in recordings:
        playthrough = db.get_one(Playthrough, recording.playthrough_id)
        left_behind[playthrough.id] = playthrough
        placed_by = [item for item in change_sets if recording.id in _placed_recordings(item)]
        changes = placed_by[-1] if placed_by else ChangeSet(db)
        changes.set(recording, **{OWN_PLACE: None})
        left.recording_ids.append(recording.id)

        if not placed_by:
            label = recording_label(db, recording)
            summary = f"“{label}” left “{playthrough.title}”."
            left.parts.append(Part("recording", recording.id, label, summary, changes))

    for playthrough in left_behind.values():
        members = select(Recording.id).where(
            Recording.playthrough_id == playthrough.id, Recording.merged_into_id.is_(None)
        )
        changes = ChangeSet(db)

        if playthrough.origin == "owner" and db.scalar(members.limit(1)) is None:
            changes.deactivate(playthrough)
            playthrough.closed_reason = "other_game"

        if changes.fields:
            summary = f"“{playthrough.title}” went, because it was empty."
            left.parts.append(Part("playthrough", playthrough.id, playthrough.title, summary, changes))

    return left


def _placed_recordings(changes: ChangeSet) -> set[UUID]:
    return {
        UUID(change.row_id)
        for change in changes.fields
        if change.row_type == "recording" and change.name == OWN_PLACE
    }


def _count_files(db: Session, result: RefreshResult) -> int:
    if not result.entries:
        return 0

    files = set(db.scalars(select(Entry.id).where(Entry.kind == "file")))

    return len(files & result.entries.keys())


def _contents_of(db: Session, recording_id: UUID | None) -> set[UUID | None]:
    return set(db.scalars(select(Rendition.content_id).where(Rendition.recording_id == recording_id)))


def _check_bulk(items: Sequence[Any]) -> None:
    if not items:
        raise InvalidRequest("Choose at least one item.", code="nothing_chosen")

    if len(items) > MAX_BULK_ITEMS:
        raise InvalidRequest(f"Choose at most {MAX_BULK_ITEMS} items at a time.", code="too_many_items")


def _is_rule(change: Any) -> bool:
    return bool(change.row_type == "game_rule")


def _get[Row](db: Session, model: type[Row], row_id: UUID | None) -> Row:
    row = db.get(model, row_id) if row_id is not None else None

    if row is None:
        raise NotFound("This item does not exist.", code="not_found")

    return row
