"""Pairs of files that may be the same one: suggested after a scan, decided by the owner."""

from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import ColumnElement, RowMapping, and_, delete, exists, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, aliased

from runback.activity.service import OWNER, record
from runback.core import clock
from runback.core.db import Json
from runback.core.errors import Conflict, NotFound
from runback.core.ids import new_id
from runback.sources import owner_data
from runback.sources.entries import Location, link_parents, mark_missing, mark_present
from runback.sources.locks import require_no_scan
from runback.sources.models import Content, ContentMatch, Dataset, Entry, Source
from runback.sources.planning import FolderPlace, PathChange, renamed_folders

ACTIVITY_SOURCE = "sources"
FILES_NAMED_IN_HISTORY = 100

Decision = Literal["accepted", "rejected"]
UNREACHABLE = ("offline", "denied", "unverified")


# ---------------------------------------------------------------- suggesting


def refresh_suggestions(db: Session) -> None:
    """Brings the open suggestions in line with where the files are now. Decisions are kept.

    Worked out from the whole library, not from the last scan: the two halves of a move are often seen
    hours apart.
    """
    db.flush()
    _drop_outdated(db)
    _suggest(db, "possible_move", _possible_moves(db))
    _suggest(db, "possible_duplicate", _possible_duplicates(db))


def _possible_moves(db: Session) -> Sequence[RowMapping]:
    """A file that is gone or out of reach, and one with the same bytes that turned up since."""
    old, new = aliased(Entry), aliased(Entry)
    old_content, new_content = aliased(Content), aliased(Content)
    old_dataset, new_dataset = aliased(Dataset), aliased(Dataset)
    old_source, new_source = aliased(Source), aliased(Source)

    return (
        db.execute(
            select(
                old_content.id.label("content_id"),
                new_content.id.label("other_content_id"),
                old.id.label("entry_id"),
                new.id.label("other_entry_id"),
            )
            .join(old_content, old_content.id == old.content_id)
            .join(old_dataset, old_dataset.id == old.dataset_id)
            .join(old_source, old_source.id == old.source_id)
            .join(
                new_content,
                and_(
                    new_content.size_bytes == old_content.size_bytes,
                    new_content.fingerprint == old_content.fingerprint,
                    new_content.fingerprint_kind == old_content.fingerprint_kind,
                ),
            )
            .join(new, new.content_id == new_content.id)
            .join(new_dataset, new_dataset.id == new.dataset_id)
            .join(new_source, new_source.id == new.source_id)
            .where(
                old.kind == "file",
                old.joined_into_id.is_(None),
                old_source.removed_at.is_(None),
                _is_out_of_reach(old, old_dataset),
                new.kind == "file",
                new.id != old.id,
                new.presence == "present",
                new.first_seen_at > old.last_seen_at,
                new_dataset.health.not_in(UNREACHABLE),
                new_source.removed_at.is_(None),
                # Empty files are all alike.
                old_content.size_bytes > 0,
                # Samples need the time as well, unless a complete scan showed that the old file is gone.
                or_(
                    old_content.fingerprint_kind == "full",
                    old.presence == "missing",
                    old.modified_at == new.modified_at,
                ),
            )
        )
        .mappings()
        .all()
    )


def _is_out_of_reach(entry: Any, dataset: Any) -> ColumnElement[bool]:
    return or_(entry.presence == "missing", dataset.health.in_(UNREACHABLE))


def _possible_duplicates(db: Session) -> Sequence[RowMapping]:
    """Two large files that are both here, with equal samples."""
    first, second = aliased(Content), aliased(Content)

    return (
        db.execute(
            select(first.id.label("content_id"), second.id.label("other_content_id"))
            .join(
                second,
                and_(
                    second.size_bytes == first.size_bytes,
                    second.fingerprint == first.fingerprint,
                    second.fingerprint_kind == first.fingerprint_kind,
                    second.id > first.id,
                ),
            )
            .where(first.fingerprint_kind == "sampled", _is_here(first.id), _is_here(second.id))
        )
        .mappings()
        .all()
    )


def _is_here(content_id: Any) -> ColumnElement[bool]:
    entry, dataset, source = aliased(Entry), aliased(Dataset), aliased(Source)

    return exists().where(
        entry.content_id == content_id,
        entry.presence == "present",
        dataset.id == entry.dataset_id,
        dataset.health.not_in(UNREACHABLE),
        source.id == entry.source_id,
        source.removed_at.is_(None),
    )


def _suggest(db: Session, reason: str, pairs: Sequence[RowMapping]) -> None:
    now = clock.now()
    rows = [
        {"id": new_id(), "reason": reason, "state": "suggested", "created_at": now, **pair} for pair in pairs
    ]

    if rows:
        db.execute(insert(ContentMatch).on_conflict_do_nothing(), rows)


def _drop_outdated(db: Session) -> None:
    """A suggestion about a file that came back, or about one that is gone again."""
    old, new, dataset = aliased(Entry), aliased(Entry), aliased(Dataset)
    is_still_possible_move = exists().where(
        old.id == ContentMatch.entry_id,
        old.joined_into_id.is_(None),
        dataset.id == old.dataset_id,
        _is_out_of_reach(old, dataset),
        new.id == ContentMatch.other_entry_id,
        new.presence == "present",
        new.content_id == ContentMatch.other_content_id,
    )
    has_two_files = and_(_is_here(ContentMatch.content_id), _is_here(ContentMatch.other_content_id))

    db.execute(
        delete(ContentMatch)
        .where(
            ContentMatch.state == "suggested",
            or_(
                and_(ContentMatch.reason == "possible_move", ~is_still_possible_move),
                and_(ContentMatch.reason == "possible_duplicate", ~has_two_files),
            ),
        )
        .execution_options(synchronize_session="fetch")
    )


# ---------------------------------------------------------------- deciding


def decide(
    db: Session,
    match_ids: list[UUID],
    decision: Decision,
    announce: Callable[[Session, Content, Entry], None],
) -> list[ContentMatch]:
    """All or none. Accepting a move gives the earlier file, with everything the owner made for it, the
    path of the one that turned up.
    """
    require_no_scan(db)
    matches = _load(db, match_ids)

    if any(match.state != "suggested" for match in matches):
        raise Conflict("One of these was decided already. Reload the list.", code="match_already_decided")

    if decision == "accepted":
        _require_one_answer_per_file(matches)

    applied: dict[UUID, Json] = {}
    moved: list[tuple[ContentMatch, Location, Location]] = []

    if decision == "accepted":
        for match in matches:
            if match.reason == "possible_move":
                before = Location.of(db.get_one(Entry, match.entry_id))
                applied[match.id] = _restore_at_new_path(db, match)
                moved.append((match, before, Location.of(db.get_one(Entry, match.entry_id))))

    folders = _move_folders(db, [(before, after) for _, before, after in moved])
    now = clock.now()

    for match in matches:
        match.state = decision
        match.decided_at = now

        if match.id in applied:
            match.evidence = {**(match.evidence or {}), "applied": applied[match.id]}

    if folders:
        # One of the matches carries the folders, so that undoing the whole decision finds them.
        first = moved[0][0]
        first.evidence = {**(first.evidence or {}), "folders": folders}

    if moved:
        link_parents(db)

    _record_decision(db, matches, decision)
    refresh_suggestions(db)

    for match, _, _ in moved:
        entry = db.get_one(Entry, match.entry_id)

        if entry.content_id is not None:
            announce(db, db.get_one(Content, entry.content_id), entry)

    return matches


def undo_decision(
    db: Session, match_ids: list[UUID], announce: Callable[[Session, Content, Entry], None]
) -> list[ContentMatch]:
    """Possible as long as both files are still where the decision put them."""
    require_no_scan(db)
    matches = _load(db, match_ids)

    if any(match.state == "suggested" for match in matches):
        raise Conflict("One of these has no decision to undo.", code="match_not_decided")

    # Folders first: the files go back below them.
    for match in matches:
        for folder in (match.evidence or {}).get("folders", ()):
            _undo_folder(db, folder)

    restored: list[Entry] = []
    kept: dict[str, list[str]] = {}
    decision_ids = {match.decision_event_id for match in matches}

    for match in matches:
        applied = (match.evidence or {}).get("applied")

        if applied is not None:
            found, kept_values = _undo_restore(db, match, applied)
            restored.append(found)

            if kept_values:
                kept[str(match.entry_id)] = kept_values

        match.state = "suggested"
        match.decided_at = None
        match.decision_event_id = None
        match.evidence = {
            name: value
            for name, value in (match.evidence or {}).items()
            if name not in ("applied", "folders")
        } or None

    if restored:
        link_parents(db)

    record(
        db,
        actor=OWNER,
        action="match.decision_undone",
        # Empty when it takes back several decisions, or one from before this was kept.
        corrects_event_id=decision_ids.pop() if len(decision_ids) == 1 else None,
        target_type="content_match",
        target_id=matches[0].id if len(matches) == 1 else None,
        summary=f"Undid the decision on {_files(len(matches))}"
        + (". What you changed since stayed with the earlier files" if kept else ""),
        changes={"match_ids": [match.id for match in matches], "kept_on_earlier_files": kept},
        facts={"files": _files_of_then(db, matches), "count": len(matches)},
        source=ACTIVITY_SOURCE,
    )

    for entry in restored:
        if entry.content_id is not None:
            announce(db, db.get_one(Content, entry.content_id), entry)

    return matches


def _load(db: Session, match_ids: list[UUID]) -> list[ContentMatch]:
    matches = list(
        db.scalars(
            select(ContentMatch)
            .where(ContentMatch.id.in_(match_ids))
            .order_by(ContentMatch.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )

    if not matches or len(matches) != len(set(match_ids)):
        raise NotFound("One of these suggestions no longer exists. Reload the list.", code="match_not_found")

    return matches


def _require_one_answer_per_file(matches: list[ContentMatch]) -> None:
    files = Counter(
        entry_id for match in matches for entry_id in (match.entry_id, match.other_entry_id) if entry_id
    )

    if files and max(files.values()) > 1:
        raise Conflict("Two of these are about the same file. Choose one of them.", code="match_ambiguous")


def _restore_at_new_path(db: Session, match: ContentMatch) -> Json:
    old = db.get_one(Entry, match.entry_id, with_for_update=True)
    found = db.get_one(Entry, match.other_entry_id, with_for_update=True)
    dataset = db.get_one(Dataset, old.dataset_id)
    is_out_of_reach = old.presence == "missing" or dataset.health in UNREACHABLE

    if not is_out_of_reach or old.joined_into_id is not None or found.presence != "present":
        raise Conflict(
            "These files changed since this was suggested. Reload the list.", code="match_outdated"
        )

    is_other_content = match.content_id != match.other_content_id

    # A merged recording must not keep versions: the games feature only looks at the one that stays.
    if is_other_content and owner_data.has_other_versions(db, match.other_content_id):
        raise Conflict(
            f"You confirmed {found.name} as a version of another recording. Separate it there first.",
            code="found_file_has_versions",
        )

    now = clock.now()
    undo: Json = {
        "location": Location.of(old).to_json(),
        "presence": old.presence,
        "missing_since": None if old.missing_since is None else old.missing_since.isoformat(),
        "hidden": found.hidden_at is not None and old.hidden_at is None,
        "contents": None,
        "judged_rules": [],
        "merged_recording_id": None,
    }

    new_location = Location.of(found)
    mark_missing(found, now)
    found.joined_into_id = old.id
    db.flush()

    new_location.apply_to(old)
    mark_present(old)
    old.access = found.access
    old.stability = found.stability
    old.hidden_at = old.hidden_at or found.hidden_at
    db.flush()

    undo["entries"] = owner_data.move_between_entries(db, found.id, old.id)

    if is_other_content:
        # Watched, marked or corrected while it counted as another file.
        undo["judged_rules"] = owner_data.move_judged_content(
            db, old.id, match.other_content_id, match.content_id
        )
        undo["contents"] = owner_data.move_between_contents(
            db, match.other_content_id, match.content_id, with_recording=True
        )
        merged = owner_data.merge_recordings(db, match.other_content_id, match.content_id)
        undo["merged_recording_id"] = None if merged is None else str(merged)

    return undo


def _undo_restore(db: Session, match: ContentMatch, undo: Json) -> tuple[Entry, list[str]]:
    """Returns the file that turned up, and the names of what the owner changed since on the other."""
    old = db.get_one(Entry, match.entry_id, with_for_update=True)
    found = db.get_one(Entry, match.other_entry_id, with_for_update=True)
    is_unchanged = (
        old.presence == "present"
        and found.joined_into_id == old.id
        and (old.source_id, old.relative_path) == (found.source_id, found.relative_path)
        and old.content_id == match.content_id
    )

    if not is_unchanged:
        raise Conflict(
            "This file moved or changed since, so this can no longer be undone.", code="cannot_undo"
        )

    before = Location.from_json(undo["location"])

    if undo["presence"] == "present" and _is_taken(db, before.source_id, before.relative_path):
        raise Conflict("Another file is at the old path now, so this cannot be undone.", code="cannot_undo")

    if undo["merged_recording_id"] is not None:
        owner_data.split_recording(db, UUID(undo["merged_recording_id"]))

    kept: list[str] = []

    if undo["contents"] is not None:
        kept = owner_data.undo_move_between_contents(db, undo["contents"])

    owner_data.undo_move_judged_content(db, undo["judged_rules"], match.other_content_id)
    owner_data.undo_move_between_entries(db, undo["entries"])

    if undo["hidden"]:
        old.hidden_at = None

    # The file at the new path may have been touched since: its own record gets the latest facts.
    latest = Location.of(old)
    before.apply_to(old)
    mark_missing(old, clock.now())
    db.flush()

    latest.apply_to(found)
    mark_present(found)
    found.joined_into_id = None

    if undo["presence"] == "present":
        mark_present(old)

    db.flush()

    return found, kept


def _is_taken(db: Session, source_id: UUID, path: str) -> bool:
    return (
        db.scalar(
            select(
                exists().where(
                    Entry.source_id == source_id, Entry.relative_path == path, Entry.presence == "present"
                )
            )
        )
        is True
    )


# ---------------------------------------------------------------- folders that come along


def _move_folders(db: Session, moved: list[tuple[Location, Location]]) -> list[Json]:
    """Folders of which every file was recognised in one new folder keep their identity too."""
    if not moved:
        return []

    source_ids = {before.source_id for before, _ in moved}
    folders = db.scalars(
        select(Entry)
        .join(Dataset, Dataset.id == Entry.dataset_id)
        .where(
            Entry.source_id.in_(source_ids),
            Entry.kind == "directory",
            Entry.relative_path != "",
            Entry.joined_into_id.is_(None),
            _is_out_of_reach(Entry, Dataset),
        )
    ).all()
    left_behind = _paths_with_files_left(db, source_ids)
    gone = [folder for folder in folders if (folder.source_id, folder.relative_path) not in left_behind]
    occupants: dict[FolderPlace, Entry] = {}

    def can_take(folder: Entry, place: FolderPlace) -> bool:
        occupant = db.scalars(
            select(Entry).where(
                Entry.source_id == place[0], Entry.relative_path == place[1], Entry.presence == "present"
            )
        ).one_or_none()

        if occupant is None or occupant.kind != "directory" or occupant.first_seen_at <= folder.last_seen_at:
            return False

        occupants[place] = occupant

        return True

    changes = [
        PathChange(before.source_id, before.relative_path, after.source_id, after.relative_path)
        for before, after in moved
    ]
    by_id = {folder.id: folder for folder in gone}
    undo: list[Json] = []

    places = renamed_folders(gone, changes, can_take)
    places.update(_folders_inside(gone, places, can_take))

    for folder_id, place in places.items():
        folder, occupant = by_id[folder_id], occupants[place]
        undo.append(
            {
                "entry_id": str(folder.id),
                "found_id": str(occupant.id),
                "location": Location.of(folder).to_json(),
                "presence": folder.presence,
                "entries": None,
            }
        )
        new_location = Location.of(occupant)
        mark_missing(occupant, clock.now())
        occupant.joined_into_id = folder.id
        db.flush()

        new_location.apply_to(folder)
        mark_present(folder)
        db.flush()
        undo[-1]["entries"] = owner_data.move_between_entries(db, occupant.id, folder.id)

    return undo


def _folders_inside(
    gone: list[Entry],
    renamed: dict[UUID, FolderPlace],
    can_take: Callable[[Entry, FolderPlace], bool],
) -> dict[UUID, FolderPlace]:
    """Folders without files below a recognised folder: the owner accepted the whole folder."""
    by_place = {(folder.source_id, folder.relative_path): folder for folder in gone}
    inside: dict[UUID, FolderPlace] = {}

    for folder in gone:
        parent, _, rest = folder.relative_path.rpartition("/")

        while parent and folder.id not in renamed:
            place = renamed.get(owner.id) if (owner := by_place.get((folder.source_id, parent))) else None

            if place is not None:
                target = (place[0], f"{place[1]}/{rest}")

                if can_take(folder, target):
                    inside[folder.id] = target

                break

            parent, _, name = parent.rpartition("/")
            rest = f"{name}/{rest}"

    return inside


def _paths_with_files_left(db: Session, source_ids: set[UUID]) -> set[FolderPlace]:
    """Folders with a file that is out of reach and that nobody has recognised elsewhere yet."""
    rows = db.execute(
        select(Entry.source_id, Entry.relative_path)
        .join(Dataset, Dataset.id == Entry.dataset_id)
        .where(
            Entry.source_id.in_(source_ids),
            Entry.kind == "file",
            Entry.presence == "present",
            Dataset.health.in_(UNREACHABLE),
        )
    )
    folders: set[FolderPlace] = set()

    for source_id, path in rows:
        folder = path.rpartition("/")[0]

        while folder:
            folders.add((source_id, folder))
            folder = folder.rpartition("/")[0]

    return folders


def _undo_folder(db: Session, undo: Json) -> None:
    folder = db.get_one(Entry, UUID(undo["entry_id"]))
    found = db.get_one(Entry, UUID(undo["found_id"]))

    if folder.relative_path != found.relative_path or found.joined_into_id != folder.id:
        raise Conflict("The folder moved since, so this can no longer be undone.", code="cannot_undo")

    owner_data.undo_move_between_entries(db, undo["entries"])
    mark_missing(folder, clock.now())
    Location.from_json(undo["location"]).apply_to(folder)
    db.flush()

    mark_present(found)
    found.joined_into_id = None

    if undo["presence"] == "present":
        mark_present(folder)

    db.flush()


# ---------------------------------------------------------------- listing


@dataclass(frozen=True)
class FolderMatch:
    """All suggested moves between two folders, so a renamed year is one question and not hundreds."""

    folder_id: UUID | None
    folder_path: str
    other_folder_id: UUID | None
    other_folder_path: str
    match_ids: list[UUID]


def by_folder(db: Session) -> list[FolderMatch]:
    """Grouped by the highest pair of folders below which the paths are equal."""
    old, new = aliased(Entry), aliased(Entry)
    rows = db.execute(
        select(ContentMatch, old, new)
        .join(old, old.id == ContentMatch.entry_id)
        .join(new, new.id == ContentMatch.other_entry_id)
        .where(ContentMatch.reason == "possible_move", ContentMatch.state == "suggested")
        .order_by(old.sort_key, ContentMatch.id)
    ).all()
    uses = Counter(entry.id for _, before, after in rows for entry in (before, after))
    groups: dict[tuple[FolderPlace, FolderPlace], list[UUID]] = defaultdict(list)

    for match, before, after in rows:
        # A file with two answers needs its own decision.
        if uses[before.id] == 1 and uses[after.id] == 1:
            old_folder, new_folder = _differing_folders(before.relative_path, after.relative_path)
            groups[(before.source_id, old_folder), (after.source_id, new_folder)].append(match.id)

    return [
        FolderMatch(
            folder_id=_folder_id(db, old_place, prefer_present=False),
            folder_path=old_place[1],
            other_folder_id=_folder_id(db, new_place, prefer_present=True),
            other_folder_path=new_place[1],
            match_ids=match_ids,
        )
        for (old_place, new_place), match_ids in groups.items()
    ]


def _differing_folders(old_path: str, new_path: str) -> tuple[str, str]:
    old_parts = old_path.split("/")[:-1]
    new_parts = new_path.split("/")[:-1]

    while old_parts and new_parts and old_parts[-1] == new_parts[-1]:
        old_parts.pop()
        new_parts.pop()

    return "/".join(old_parts), "/".join(new_parts)


def _folder_id(db: Session, place: FolderPlace, *, prefer_present: bool) -> UUID | None:
    folders = db.scalars(
        select(Entry)
        .where(
            Entry.source_id == place[0],
            Entry.relative_path == place[1],
            Entry.kind == "directory",
            Entry.joined_into_id.is_(None),
        )
        .order_by(Entry.id)
    ).all()

    if prefer_present:
        folders = [folder for folder in folders if folder.presence == "present"]

    return folders[-1].id if folders else None


# ---------------------------------------------------------------- history


def _record_decision(db: Session, matches: list[ContentMatch], decision: Decision) -> None:
    verb = "Accepted" if decision == "accepted" else "Rejected"
    parent = record(
        db,
        actor=OWNER,
        action=f"match.{decision}",
        target_type="content_match",
        target_id=matches[0].id if len(matches) == 1 else None,
        outcome="rejected" if decision == "rejected" else "succeeded",
        summary=f"{verb} that {_files(len(matches))} may be the same as another",
        changes={"match_ids": [match.id for match in matches]},
        facts={"files": _files_of_then(db, matches), "count": len(matches)},
        source=ACTIVITY_SOURCE,
    )

    for match in matches:
        match.decision_event_id = parent.id
        applied = (match.evidence or {}).get("applied")

        if applied is None or match.entry_id is None:
            continue

        entry = db.get_one(Entry, match.entry_id)
        record(
            db,
            actor=OWNER,
            action="file.moved",
            target_type="entry",
            target_id=entry.id,
            target_label=entry.name,
            summary=f"{entry.name} was recognised at its new place",
            changes={"path": {"before": applied["location"]["relative_path"], "after": entry.relative_path}},
            source=ACTIVITY_SOURCE,
            parent_event_id=parent.id,
        )


def _files_of_then(db: Session, matches: Sequence[ContentMatch]) -> list[Json]:
    """Both files of the first pairs, by name. A folder can hold thousands; `match_ids` has them all."""
    some = matches[:FILES_NAMED_IN_HISTORY]
    entry_ids = {item for match in some for item in (match.entry_id, match.other_entry_id) if item}
    names = dict(db.execute(select(Entry.id, Entry.name).where(Entry.id.in_(entry_ids))).all())

    return [
        {"id": str(item), "name": names[item]}
        for match in some
        for item in (match.entry_id, match.other_entry_id)
        if item is not None
    ]


def _files(count: int) -> str:
    return "1 file" if count == 1 else f"{count} files"
