"""Reading games, playthroughs and recordings for the screens. Changes nothing.

Hidden files are left out of every list here, but count in the recorded time.
"""

from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import asdict, dataclass
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session

from runback.core.enums import MediaKind
from runback.core.errors import InvalidRequest, NotFound
from runback.core.names import name_key, natural_sort_key
from runback.core.pagination import CursorValue, decode_cursor, encode_cursor
from runback.games.companions import link_target, merged_recording_ids
from runback.games.decisions import live_game, resolve_recording, rule_label
from runback.games.models import (
    CompanionLink,
    CopyCandidate,
    Game,
    GameAlias,
    GameAssignment,
    GameRule,
    Playthrough,
    Recording,
    Rendition,
)
from runback.games.playthroughs import (
    date_order,
    get_playthrough,
    organisation_revision,
    playthroughs_of,
    shown_order,
)
from runback.games.schemas import (
    AliasOut,
    Availability,
    CompanionOut,
    CopySuggestionOut,
    CorrectionOut,
    DateClueOut,
    FileRef,
    FolderRef,
    GameCandidateOut,
    GameDetail,
    GameItem,
    GameLine,
    GameList,
    GameOptionOut,
    GameRef,
    GameYear,
    Gap,
    LinkCandidate,
    NoGameSummary,
    Organisation,
    OrganisedPlaythrough,
    PlaythroughDetail,
    PlaythroughItem,
    PlaythroughRef,
    PlaythroughStep,
    RecordedTimeOut,
    RecordingDate,
    RecordingDetail,
    RecordingItem,
    SourceRef,
    VersionOut,
)
from runback.games.titlebook import TitleBook
from runback.games.totals import (
    RecordedTime,
    recorded_time_by_game,
    recorded_time_by_playthrough,
    recording_lengths,
)
from runback.media.models import MediaProbe
from runback.sources.models import Dataset, Entry, Source

GameSort = Literal["title", "recorded_time", "newest"]
RecordingSort = Literal["oldest", "newest", "name"]

MAX_LINK_CANDIDATES = 50

SortKey = tuple[CursorValue, ...]


@dataclass(frozen=True)
class FileRow:
    entry: Entry
    dataset: Dataset
    source: Source
    game_id: UUID | None

    @property
    def hidden(self) -> bool:
        return self.entry.hidden_at is not None or self.source.removed_at is not None


# ---------------------------------------------------------------- files


def load_files(db: Session, condition: ColumnElement[bool]) -> list[FileRow]:
    """Present files and folders, in natural order."""
    rows = db.execute(
        select(Entry, Dataset, Source, GameAssignment.game_id)
        .join(Dataset, Dataset.id == Entry.dataset_id)
        .join(Source, Source.id == Entry.source_id)
        .outerjoin(GameAssignment, GameAssignment.entry_id == Entry.id)
        .where(Entry.presence == "present", condition)
        .order_by(Entry.sort_key, Entry.id)
    )

    return [FileRow(*row) for row in rows]


def files_by_content(db: Session, content_ids: Collection[UUID]) -> dict[UUID, list[FileRow]]:
    found: dict[UUID, list[FileRow]] = defaultdict(list)

    if content_ids:
        for row in load_files(db, Entry.content_id.in_(content_ids)):
            if row.entry.content_id is not None:
                found[row.entry.content_id].append(row)

    return found


def file_ref(row: FileRow) -> FileRef:
    entry = row.entry

    return FileRef(
        entry_id=entry.id,
        content_id=entry.content_id,
        name=entry.name,
        path=entry.relative_path,
        source=_source_ref(row.source),
        year=row.dataset.year,
        media_kind=entry.media_kind,
        size_bytes=entry.size_bytes,
        modified_at=entry.modified_at,
        availability=availability(row),
        hidden=row.hidden,
    )


def availability(row: FileRow) -> Availability:
    """Derived on reading, never stored: an offline source says nothing about its files."""
    entry, dataset, source = row.entry, row.dataset, row.source
    health = {source.health, dataset.health}

    if entry.presence == "missing":
        return "missing"

    if not source.enabled or "offline" in health:
        return "offline"

    if "denied" in health or entry.access == "denied":
        return "no_access"

    if entry.access == "excluded":
        return "excluded"

    if entry.access == "unreadable":
        return "unreadable"

    if source.health == "unverified" or dataset.health in ("unverified", "unknown"):
        return "not_checked"

    return "growing" if entry.stability == "growing" else "available"


# ---------------------------------------------------------------- recordings


def recording_items(db: Session, recording_ids: Collection[UUID]) -> dict[UUID, RecordingItem]:
    """Recordings without a file that is still there are left out."""
    if not recording_ids:
        return {}

    recordings = list(db.scalars(select(Recording).where(Recording.id.in_(recording_ids))))
    renditions: dict[UUID, list[Rendition]] = defaultdict(list)

    for rendition in db.scalars(
        select(Rendition)
        .where(Rendition.recording_id.in_(recording_ids), Rendition.link_state == "accepted")
        .order_by(Rendition.home_recording_id.is_not(None), Rendition.part_index, Rendition.id)
    ):
        renditions[rendition.recording_id].append(rendition)

    content_ids = [rendition.content_id for found in renditions.values() for rendition in found]
    files = files_by_content(db, content_ids)
    durations = _durations(db, content_ids)
    lengths = recording_lengths(db, recording_ids)
    games = game_refs(db)
    playthroughs = _playthrough_refs(db, {item.playthrough_id for item in recordings})
    open_copies = _open_copy_counts(db, content_ids)
    items: dict[UUID, RecordingItem] = {}

    for recording in recordings:
        versions = [_version(item, files, durations) for item in renditions[recording.id]]
        all_files = [file for version in versions for file in version.files]

        if not all_files:
            continue

        items[recording.id] = RecordingItem(
            id=recording.id,
            title=recording.title or all_files[0].name,
            has_own_title=recording.title is not None,
            game=game_line(recording, games),
            playthrough=playthroughs.get(recording.playthrough_id) if recording.playthrough_id else None,
            position=recording.position,
            date=recording_date(recording),
            duration_ms=lengths.get(recording.id),
            versions=versions,
            hidden=all(file.hidden for file in all_files),
            is_new=recording.reviewed_at is None,
            possible_copies=sum(open_copies.get(version.content_id, 0) for version in versions),
        )

    return items


def visible_recordings(db: Session, condition: ColumnElement[bool]) -> list[RecordingItem]:
    ids = set(db.scalars(select(Recording.id).where(Recording.merged_into_id.is_(None), condition)))

    return [item for item in recording_items(db, ids).values() if not item.hidden]


def game_line(recording: Recording, games: dict[UUID, GameRef]) -> GameLine:
    evidence = recording.game_evidence or {}

    return GameLine(
        state=evidence.get("state", "none"),
        game=games.get(recording.game_id) if recording.game_id else None,
        origin=recording.game_origin,
        reason=evidence.get("reason", "Not looked at yet."),
        candidates=[GameCandidateOut.model_validate(item) for item in evidence.get("candidates", [])],
        options=[
            GameOptionOut(
                game=games.get(UUID(option["game_id"])) if option["game_id"] else None,
                origin=option["origin"],
                reason=option["reason"],
                entry_id=UUID(option["entry_id"]),
            )
            for option in evidence.get("options", [])
        ],
    )


def recording_date(recording: Recording) -> RecordingDate:
    evidence = recording.date_evidence or {}
    set_by_owner = recording.recorded_origin == "owner"

    return RecordingDate(
        recorded_local=recording.recorded_local,
        recorded_precision=recording.recorded_precision,
        recorded_origin=recording.recorded_origin,
        set_by_owner=set_by_owner,
        state=evidence.get("state", "none"),
        clues=[DateClueOut.model_validate(clue) for clue in evidence.get("clues", [])],
    )


def get_recording(db: Session, recording_id: UUID) -> RecordingDetail:
    recording = resolve_recording(db, recording_id)
    item = recording_items(db, {recording.id}).get(recording.id)

    if item is None:
        # Its files are gone or were replaced; what the owner made is still there.
        item = _recording_without_files(db, recording)

    content_ids = [version.content_id for version in item.versions]
    either = CopyCandidate.content_id.in_(content_ids) | CopyCandidate.other_content_id.in_(content_ids)
    merged_ids = merged_recording_ids(db, recording.id)
    entry_ids = [file.entry_id for version in item.versions for file in version.files]

    return RecordingDetail(
        **item.model_dump(),
        copy_suggestions=copy_suggestions(db, either & (CopyCandidate.state == "suggested")),
        companions=companions(db, CompanionLink.recording_id.in_(merged_ids)),
        corrections=corrections(db, GameRule.recording_id.in_(merged_ids) | GameRule.entry_id.in_(entry_ids)),
    )


def order_in_playthrough(item: RecordingItem) -> SortKey:
    return shown_order(item.position, item.date.recorded_local, item.title, item.id)


def order_by_date(item: RecordingItem) -> SortKey:
    return date_order(item.date.recorded_local, item.title, item.id)


def order_by_name(item: RecordingItem) -> SortKey:
    return natural_sort_key(item.title), str(item.id)


def paginate[Item](
    items: Iterable[Item],
    key: Callable[[Item], SortKey],
    *,
    name: str,
    cursor: str | None,
    limit: int,
    descending: bool = False,
) -> tuple[list[Item], str | None, int]:
    """A page of a list that is worked out in memory. The cursor holds the key of the last item, so an
    item that disappears between two pages does no harm. `name`: the list and its order. The cursor
    starts with it, because another order can have keys of the same shape.
    """
    ordered = sorted(items, key=key, reverse=descending)
    remaining = ordered

    if cursor is not None and ordered:
        found_name, *values = decode_cursor(cursor, length=len(key(ordered[0])) + 1)
        last = tuple(values)

        try:
            if found_name != name:
                raise TypeError("a cursor of another list")

            remaining = [item for item in ordered if (key(item) < last if descending else key(item) > last)]
        except TypeError as error:
            raise InvalidRequest(
                "This page link is no longer valid. Open the list again.", code="invalid_cursor"
            ) from error

    page = remaining[:limit]
    next_cursor = encode_cursor((name, *key(page[-1]))) if len(remaining) > limit else None

    return page, next_cursor, len(ordered)


def list_recordings_of_game(
    db: Session,
    game_id: UUID,
    *,
    year: int | None,
    source_id: UUID | None,
    playthrough_id: UUID | None,
    sort: RecordingSort,
    cursor: str | None,
    limit: int,
) -> tuple[list[RecordingItem], str | None, int]:
    """Also recordings of which only some files are under this game, until the owner settles that."""
    game = live_game(db, game_id)
    assigned = (
        select(Rendition.recording_id)
        .join(Entry, Entry.content_id == Rendition.content_id)
        .join(GameAssignment, GameAssignment.entry_id == Entry.id)
        .where(GameAssignment.game_id == game.id, Entry.presence == "present")
    )
    in_conflict = Recording.game_evidence["state"].astext == "conflict"
    items = visible_recordings(
        db, (Recording.game_id == game.id) | (in_conflict & Recording.id.in_(assigned))
    )
    chosen = [
        item
        for item in items
        if _has_file(item, year=year, source_id=source_id)
        and (playthrough_id is None or (item.playthrough and item.playthrough.id == playthrough_id))
    ]
    key = order_by_name if sort == "name" else order_by_date

    name = f"recordings_of_game:{sort}"

    return paginate(chosen, key, name=name, cursor=cursor, limit=limit, descending=sort == "newest")


def list_recordings_without_game(
    db: Session, *, cursor: str | None, limit: int
) -> tuple[list[RecordingItem], str | None, int]:
    items = visible_recordings(db, Recording.game_id.is_(None))

    return paginate(items, order_by_name, name="recordings_without_game", cursor=cursor, limit=limit)


def list_new_recordings(
    db: Session, *, cursor: str | None, limit: int
) -> tuple[list[RecordingItem], str | None, int]:
    """What the owner has not confirmed or dismissed yet, the latest first."""

    # Ids are made in order of time.
    def by_arrival(item: RecordingItem) -> SortKey:
        return (str(item.id),)

    items = visible_recordings(db, Recording.reviewed_at.is_(None))

    return paginate(items, by_arrival, name="new_recordings", cursor=cursor, limit=limit, descending=True)


# ---------------------------------------------------------------- games


def list_games(
    db: Session, *, query: str | None, year: int | None, source_id: UUID | None, sort: GameSort
) -> GameList:
    items = _game_items(db, None, year=year, source_id=source_id)

    if query:
        found = _games_named(db, query)
        items = [item for item in items if item.id in found]

    items.sort(key=lambda item: natural_sort_key(item.title))

    if sort == "recorded_time":
        items.sort(key=lambda item: item.recorded_time.total_ms, reverse=True)
    elif sort == "newest":
        items.sort(key=lambda item: item.years[-1:] or [0], reverse=True)

    without_game = visible_recordings(db, Recording.game_id.is_(None))

    return GameList(items=items, without_game=NoGameSummary(recordings=len(without_game)))


def get_game(db: Session, game_id: UUID) -> GameDetail:
    game = live_game(db, game_id)
    items = _game_items(db, game, year=None, source_id=None)
    item = items[0]
    rows = [row for row in load_files(db, GameAssignment.game_id == game.id) if not row.hidden]
    groups: dict[tuple[UUID, int | None], list[FileRow]] = defaultdict(list)

    for row in rows:
        groups[(row.source.id, row.dataset.year)].append(row)

    folder_facts = {
        assignment.entry_id: assignment
        for assignment in db.scalars(
            select(GameAssignment)
            .join(Entry, Entry.id == GameAssignment.entry_id)
            .where(GameAssignment.game_id == game.id, Entry.kind == "directory")
        )
    }

    return GameDetail(
        **item.model_dump(),
        aliases=[alias_out(alias) for alias in _aliases(db, game.id)],
        by_year=[
            _game_year(found)
            for _, found in sorted(groups.items(), key=lambda group: (group[0][1] or 0, str(group[0][0])))
        ],
        game_folders=[
            FolderRef(
                entry_id=row.entry.id,
                path=row.entry.relative_path,
                source=_source_ref(row.source),
                year=row.dataset.year,
                reason=folder_facts[row.entry.id].reason,
                origin=folder_facts[row.entry.id].origin,
            )
            for row in _topmost([row for row in rows if row.entry.kind == "directory"])
        ],
    )


def list_files_of_game(
    db: Session,
    game_id: UUID,
    *,
    media_kind: MediaKind | None,
    year: int | None,
    source_id: UUID | None,
    cursor: str | None,
    limit: int,
) -> tuple[list[FileRef], str | None, int]:
    game = live_game(db, game_id)
    condition = (GameAssignment.game_id == game.id) & (Entry.kind == "file")

    if media_kind is not None:
        condition &= Entry.media_kind == media_kind

    if year is not None:
        condition &= Dataset.year == year

    if source_id is not None:
        condition &= Entry.source_id == source_id

    files = [file_ref(row) for row in load_files(db, condition) if not row.hidden]

    def by_path(file: FileRef) -> SortKey:
        return natural_sort_key(file.path), str(file.entry_id)

    return paginate(files, by_path, name="files_of_game", cursor=cursor, limit=limit)


def list_possible_recordings(
    db: Session, game_id: UUID, *, cursor: str | None, limit: int
) -> tuple[list[RecordingItem], str | None, int]:
    """ "Does this belong here?": recordings without a game for which this one is a candidate."""
    game = live_game(db, game_id)
    items = [
        item
        for item in visible_recordings(db, Recording.game_id.is_(None))
        if any(candidate.game_id == game.id for candidate in item.game.candidates)
    ]

    return paginate(items, order_by_date, name="possible_recordings", cursor=cursor, limit=limit)


def game_refs(db: Session) -> dict[UUID, GameRef]:
    """Every game id, also of a merged game, with the game it stands for now."""
    titles = TitleBook(db)
    refs: dict[UUID, GameRef] = {}

    for game_id in db.scalars(select(Game.id)):
        game = titles.final(game_id)

        if game is not None:
            refs[game_id] = GameRef(id=game.id, title=game.title)

    return refs


def alias_out(alias: GameAlias) -> AliasOut:
    evidence = alias.evidence or {}

    return AliasOut(
        id=alias.id,
        alias=alias.alias,
        origin=alias.origin,
        state=alias.state,
        kind=evidence.get("kind"),
        reason=evidence.get("reason"),
    )


def _game_items(
    db: Session, only: Game | None, *, year: int | None, source_id: UUID | None
) -> list[GameItem]:
    games = [only] if only else TitleBook(db).live_games()
    condition = GameAssignment.game_id == only.id if only else GameAssignment.game_id.is_not(None)
    rows_of: dict[UUID, list[FileRow]] = defaultdict(list)

    for row in load_files(db, condition):
        if row.game_id is None or row.hidden:
            continue

        if (year is None or row.dataset.year == year) and source_id in (None, row.source.id):
            rows_of[row.game_id].append(row)

    times = recorded_time_by_game(db, {only.id} if only else None)
    recordings: dict[UUID, set[UUID]] = defaultdict(set)
    conflicts: dict[UUID, set[UUID]] = defaultdict(set)
    recording_of = _recordings_by_content(db)

    for game_id, rows in rows_of.items():
        for row in rows:
            if row.entry.kind != "file" or row.entry.media_kind != "video" or row.entry.content_id is None:
                continue

            recording_id, recording_game_id, state = recording_of.get(
                row.entry.content_id, (None, None, None)
            )

            if recording_id is None:
                continue

            if recording_game_id == game_id:
                recordings[game_id].add(recording_id)
            elif state == "conflict":
                conflicts[game_id].add(recording_id)

    possible = _candidate_counts(db)
    aliases = dict(
        db.execute(
            select(GameAlias.game_id, func.count())
            .where(GameAlias.state == "suggested")
            .group_by(GameAlias.game_id)
        ).all()
    )
    items: list[GameItem] = []

    for game in games:
        rows = rows_of.get(game.id, [])

        # A game whose folders are gone is not listed, unless the owner made it. With a filter, only hits.
        if not rows and only is None and (game.origin == "suggested" or year or source_id):
            continue

        files = [row for row in rows if row.entry.kind == "file"]
        kinds = [row.entry.media_kind for row in files]
        sources = {row.source.id: _source_ref(row.source) for row in rows}
        covers = [
            row for row in files if row.entry.media_kind == "video" and availability(row) == "available"
        ]

        items.append(
            GameItem(
                id=game.id,
                title=game.title,
                origin=game.origin,
                years=sorted({row.dataset.year for row in rows if row.dataset.year is not None}),
                sources=sorted(sources.values(), key=lambda source: source.name),
                folders=len(_topmost([row for row in rows if row.entry.kind == "directory"])),
                recordings=len(recordings[game.id]),
                images=kinds.count("image"),
                pdfs=kinds.count("pdf"),
                other_files=len(kinds) - kinds.count("image") - kinds.count("pdf") - kinds.count("video"),
                away_files=sum(availability(row) in ("offline", "no_access") for row in files),
                recorded_time=time_out(times.get(game.id, RecordedTime())),
                possible_recordings=possible.get(game.id, 0),
                conflicts=len(conflicts[game.id]),
                suggested_aliases=aliases.get(game.id, 0),
                cover_content_id=covers[0].entry.content_id if covers else None,
            )
        )

    return items


def _games_named(db: Session, query: str) -> set[UUID]:
    """Games of which the title or an accepted name contains the words, ignoring case and separators."""
    key = name_key(query)
    titles = TitleBook(db)
    names = [(game.id, game.title_key) for game in db.scalars(select(Game))]
    names += [
        (alias.game_id, alias.alias_key)
        for alias in db.scalars(select(GameAlias).where(GameAlias.state != "rejected"))
        if alias.state == "accepted" or (alias.evidence or {}).get("kind") == "same_name"
    ]

    return {
        final_id
        for game_id, name in names
        if key in name and (final_id := titles.final_id(game_id)) is not None
    }


def _candidate_counts(db: Session) -> dict[UUID, int]:
    """How many recordings without a game may belong to each game."""
    counts: dict[UUID, int] = defaultdict(int)

    for item in visible_recordings(db, Recording.game_id.is_(None)):
        for game_id in {candidate.game_id for candidate in item.game.candidates}:
            if game_id is not None:
                counts[game_id] += 1

    return counts


def _recordings_by_content(db: Session) -> dict[UUID, tuple[UUID, UUID | None, str | None]]:
    rows = db.execute(
        select(
            Rendition.content_id, Recording.id, Recording.game_id, Recording.game_evidence["state"].astext
        ).join(Recording, Recording.id == Rendition.recording_id)
    )

    return {content_id: (recording_id, game_id, state) for content_id, recording_id, game_id, state in rows}


def _game_year(rows: list[FileRow]) -> GameYear:
    first = rows[0]
    files = [row for row in rows if row.entry.kind == "file"]
    # A dataset can be healthy while the source it is part of is away.
    health = first.source.health if first.source.health in ("offline", "denied") else first.dataset.health

    return GameYear(
        source=_source_ref(first.source),
        year=first.dataset.year,
        recordings=len({row.entry.content_id for row in files if row.entry.media_kind == "video"}),
        files=len(files),
        folders=len(_topmost([row for row in rows if row.entry.kind == "directory"])),
        health=health,
        last_complete_scan_at=first.dataset.last_complete_scan_at,
    )


def _topmost(folders: list[FileRow]) -> list[FileRow]:
    """Without the folders inside another one of the list."""
    paths = {(row.source.id, row.entry.relative_path) for row in folders}

    def is_inside_another(row: FileRow) -> bool:
        parts = row.entry.relative_path.split("/")
        return any((row.source.id, "/".join(parts[:depth])) in paths for depth in range(1, len(parts)))

    return [row for row in folders if not is_inside_another(row)]


def _aliases(db: Session, game_id: UUID) -> list[GameAlias]:
    query = select(GameAlias).where(GameAlias.game_id == game_id, GameAlias.state != "rejected")

    return list(db.scalars(query.order_by(GameAlias.alias, GameAlias.id)))


# ---------------------------------------------------------------- playthroughs


def list_playthroughs(db: Session, game_id: UUID) -> list[PlaythroughItem]:
    return [item for item, _ in _playthroughs_with_recordings(db, live_game(db, game_id).id)]


def get_organisation(db: Session, game_id: UUID) -> Organisation:
    game = live_game(db, game_id)
    grouped = _playthroughs_with_recordings(db, game.id)
    placed = {item.id for _, recordings in grouped for item in recordings}
    ungrouped = [
        item for item in visible_recordings(db, Recording.game_id == game.id) if item.id not in placed
    ]
    content_ids = {
        version.content_id
        for item in (*ungrouped, *(item for _, recordings in grouped for item in recordings))
        for version in item.versions
    }
    either = CopyCandidate.content_id.in_(content_ids) | CopyCandidate.other_content_id.in_(content_ids)

    return Organisation(
        game=GameRef(id=game.id, title=game.title),
        revision=organisation_revision(db, game.id),
        playthroughs=[
            OrganisedPlaythrough(**item.model_dump(), recordings=recordings) for item, recordings in grouped
        ],
        ungrouped=sorted(ungrouped, key=order_by_date),
        copy_suggestions=copy_suggestions(db, either & (CopyCandidate.state == "suggested")),
    )


def get_playthrough_detail(db: Session, playthrough_id: UUID) -> PlaythroughDetail:
    playthrough = get_playthrough(db, playthrough_id)
    game = game_refs(db).get(playthrough.game_id)

    if game is None:
        raise NotFound("The game of this playthrough does not exist any more.", code="playthrough_not_found")

    recordings = _playthrough_recordings(db, [playthrough.id])[playthrough.id]
    # Without a date and without a place given by the owner, any position would be a guess.
    undated = [item for item in recordings if item.date.recorded_local is None and item.position is None]
    ordered = [item for item in recordings if item not in undated]
    steps: list[PlaythroughStep] = []
    previous: RecordingItem | None = None

    for item in ordered:
        steps.append(PlaythroughStep(recording=item, gap_before=_gap(previous, item)))
        previous = item

    return PlaythroughDetail(
        **_playthrough_item(db, playthrough, recordings).model_dump(),
        game=game,
        recordings=steps,
        undated=undated,
        companions=companions(db, CompanionLink.playthrough_id == playthrough.id),
    )


def playthrough_order(db: Session, playthrough_id: UUID) -> list[UUID]:
    """The visible recordings of a playthrough in the order to watch them."""
    return [item.id for item in _playthrough_recordings(db, [playthrough_id])[playthrough_id]]


def _playthroughs_with_recordings(
    db: Session, game_id: UUID
) -> list[tuple[PlaythroughItem, list[RecordingItem]]]:
    playthroughs = playthroughs_of(db, game_id)
    recordings = _playthrough_recordings(db, [item.id for item in playthroughs])
    result = [
        (_playthrough_item(db, playthrough, recordings[playthrough.id]), recordings[playthrough.id])
        for playthrough in playthroughs
        # A suggestion whose recordings went elsewhere is no longer worth showing.
        if recordings[playthrough.id] or playthrough.origin == "owner"
    ]

    def by_position_then_date(pair: tuple[PlaythroughItem, list[RecordingItem]]) -> SortKey:
        item, _ = pair
        first = item.first_local

        return (
            item.position,
            first is None,
            first.isoformat() if first else "",
            natural_sort_key(item.title),
            str(item.id),
        )

    return sorted(result, key=by_position_then_date)


def _playthrough_recordings(db: Session, playthrough_ids: list[UUID]) -> dict[UUID, list[RecordingItem]]:
    found: dict[UUID, list[RecordingItem]] = defaultdict(list)

    for item in visible_recordings(db, Recording.playthrough_id.in_(playthrough_ids)):
        if item.playthrough is not None:
            found[item.playthrough.id].append(item)

    for recordings in found.values():
        recordings.sort(key=order_in_playthrough)

    return found


def _playthrough_item(
    db: Session, playthrough: Playthrough, recordings: list[RecordingItem]
) -> PlaythroughItem:
    dates = [item.date.recorded_local for item in recordings if item.date.recorded_local is not None]
    time = recorded_time_by_playthrough(db, {playthrough.id}).get(playthrough.id, RecordedTime())

    return PlaythroughItem(
        id=playthrough.id,
        title=playthrough.title,
        origin=playthrough.origin,
        position=playthrough.position,
        recorded_time=time_out(time),
        first_local=min(dates, default=None),
        last_local=max(dates, default=None),
    )


def _gap(previous: RecordingItem | None, item: RecordingItem) -> Gap | None:
    """None when it cannot be known, or when the owner's order goes back in time."""
    if previous is None or previous.date.recorded_local is None or item.date.recorded_local is None:
        return None

    precisions = {previous.date.recorded_precision, item.date.recorded_precision}

    if precisions & {"year", "month"}:
        return None

    days = (item.date.recorded_local.date() - previous.date.recorded_local.date()).days
    gap_ms: int | None = None

    if "day" not in precisions and previous.duration_ms is not None:
        between = item.date.recorded_local - previous.date.recorded_local
        gap_ms = round(between.total_seconds() * 1000) - previous.duration_ms

    if days < 0 or (gap_ms is not None and gap_ms < 0):
        return None

    return Gap(days=days, ms=gap_ms)


# ---------------------------------------------------------------- copies, links and corrections


def copy_suggestions(db: Session, condition: ColumnElement[bool]) -> list[CopySuggestionOut]:
    """Pairs of which both files are still there and shown."""
    candidates = list(db.scalars(select(CopyCandidate).where(condition).order_by(CopyCandidate.id)))
    content_ids = {
        content_id for item in candidates for content_id in (item.content_id, item.other_content_id)
    }
    files = files_by_content(db, content_ids)
    recordings = dict(
        db.execute(
            select(Rendition.content_id, Recording)
            .join(Recording, Recording.id == Rendition.recording_id)
            .where(Rendition.content_id.in_(content_ids))
        ).all()
    )
    playthroughs = _playthrough_refs(db, {recording.playthrough_id for recording in recordings.values()})
    found: list[CopySuggestionOut] = []

    for candidate in candidates:
        shown = [
            [file_ref(row) for row in files.get(content_id, []) if not row.hidden]
            for content_id in (candidate.content_id, candidate.other_content_id)
        ]

        if not all(shown):
            continue

        original = recordings[candidate.content_id]
        copy = recordings[candidate.other_content_id]
        evidence = candidate.evidence or {}
        found.append(
            CopySuggestionOut(
                id=candidate.id,
                relation=candidate.relation,
                state=candidate.state,
                confidence=candidate.confidence,
                reason=evidence.get("reason", ""),
                difference_ms=evidence.get("difference_ms"),
                several_originals=bool(evidence.get("ambiguous")),
                original_recording_id=original.id,
                copy_recording_id=copy.id,
                original_content_id=candidate.content_id,
                copy_content_id=candidate.other_content_id,
                original_files=shown[0],
                copy_files=shown[1],
                original_playthrough=playthroughs.get(original.playthrough_id)
                if original.playthrough_id
                else None,
                copy_playthrough=playthroughs.get(copy.playthrough_id) if copy.playthrough_id else None,
            )
        )

    return found


def open_copy_suggestions(db: Session) -> list[CopySuggestionOut]:
    return copy_suggestions(db, CopyCandidate.state == "suggested")


def companions(db: Session, condition: ColumnElement[bool]) -> list[CompanionOut]:
    """Accepted and suggested links whose file is there and shown."""
    links = list(
        db.scalars(
            select(CompanionLink)
            .where(CompanionLink.state != "rejected", condition)
            .order_by(CompanionLink.id)
        )
    )
    files = {row.entry.id: row for row in load_files(db, Entry.id.in_([link.entry_id for link in links]))}
    found: list[CompanionOut] = []

    for link in links:
        row = files.get(link.entry_id)
        target = link_target(db, link)

        if row is None or row.hidden or target is None:
            continue

        found.append(
            CompanionOut(
                id=link.id,
                file=file_ref(row),
                origin=link.origin,
                state=link.state,
                reason=(link.evidence or {}).get("reason"),
                target_type=target[0],
                target_id=target[1],
                target_title=target[2],
            )
        )

    return found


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


def corrections(db: Session, condition: ColumnElement[bool] | None = None) -> list[CorrectionOut]:
    """Active corrections, the newest first."""
    query = select(GameRule).where(GameRule.revoked_at.is_(None))

    if condition is not None:
        query = query.where(condition)

    rules = list(db.scalars(query.order_by(GameRule.created_at.desc(), GameRule.id.desc())))
    games = game_refs(db)
    used = dict(
        db.execute(
            select(GameAssignment.rule_id, func.count())
            .join(Entry, Entry.id == GameAssignment.entry_id)
            .where(Entry.kind == "file", Entry.presence == "present")
            .group_by(GameAssignment.rule_id)
        ).all()
    )
    entries = {
        entry.id: entry
        for entry in db.scalars(select(Entry).where(Entry.id.in_([rule.entry_id for rule in rules])))
    }
    sources = {source.id: _source_ref(source) for source in db.scalars(select(Source))}

    def applies(rule: GameRule) -> bool:
        if rule.scope == "recording":
            return used.get(rule.id, 0) > 0

        entry = entries.get(rule.entry_id) if rule.entry_id else None

        if entry is None:
            return rule.scope == "pattern"

        return entry.presence == "present" and rule.content_id in (None, entry.content_id)

    return [
        CorrectionOut(
            id=rule.id,
            scope=rule.scope,
            label=rule_label(db, rule),
            game=games.get(rule.game_id) if rule.game_id else None,
            pattern=rule.pattern,
            entry_id=rule.entry_id,
            recording_id=rule.recording_id,
            path=entries[rule.entry_id].relative_path if rule.entry_id in entries else None,
            source=sources.get(rule.source_id) if rule.source_id else None,
            created_at=rule.created_at,
            applies=applies(rule),
            files=used.get(rule.id, 0),
        )
        for rule in rules
    ]


# ---------------------------------------------------------------- helpers


def time_out(time: RecordedTime) -> RecordedTimeOut:
    return RecordedTimeOut(**asdict(time))


def _source_ref(source: Source) -> SourceRef:
    return SourceRef(id=source.id, name=source.display_name)


def _version(
    rendition: Rendition, files: dict[UUID, list[FileRow]], durations: dict[UUID, int | None]
) -> VersionOut:
    evidence = rendition.evidence or {}

    return VersionOut(
        content_id=rendition.content_id,
        role=rendition.role,
        is_original=rendition.home_recording_id is None,
        alignment=rendition.alignment,
        offset_ms=rendition.offset_ms,
        alignment_reason=evidence.get("reason"),
        checked_by=evidence.get("checked_by"),
        duration_ms=durations.get(rendition.content_id),
        files=[file_ref(row) for row in files.get(rendition.content_id, [])],
    )


def _recording_without_files(db: Session, recording: Recording) -> RecordingItem:
    renditions = list(db.scalars(select(Rendition).where(Rendition.recording_id == recording.id)))
    durations = _durations(db, [item.content_id for item in renditions])
    playthroughs = _playthrough_refs(db, {recording.playthrough_id})

    return RecordingItem(
        id=recording.id,
        title=recording.title or "Recording",
        has_own_title=recording.title is not None,
        game=game_line(recording, game_refs(db)),
        playthrough=playthroughs.get(recording.playthrough_id) if recording.playthrough_id else None,
        position=recording.position,
        date=recording_date(recording),
        duration_ms=max((value for value in durations.values() if value is not None), default=None),
        versions=[_version(item, {}, durations) for item in renditions],
        hidden=False,
        is_new=False,
        possible_copies=0,
    )


def _durations(db: Session, content_ids: Sequence[UUID]) -> dict[UUID, int | None]:
    query = select(MediaProbe.content_id, MediaProbe.duration_ms).where(
        MediaProbe.content_id.in_(content_ids)
    )

    return dict(db.execute(query).all())


def _playthrough_refs(db: Session, ids: Collection[UUID | None]) -> dict[UUID, PlaythroughRef]:
    wanted = [item for item in ids if item is not None]
    query = select(Playthrough).where(Playthrough.id.in_(wanted), Playthrough.removed_at.is_(None))

    return {
        item.id: PlaythroughRef(id=item.id, title=item.title, origin=item.origin)
        for item in db.scalars(query)
    }


def _open_copy_counts(db: Session, content_ids: Sequence[UUID]) -> dict[UUID, int]:
    counts: dict[UUID, int] = defaultdict(int)
    pairs: Any = db.execute(
        select(CopyCandidate.content_id, CopyCandidate.other_content_id).where(
            CopyCandidate.state == "suggested",
            CopyCandidate.content_id.in_(content_ids) | CopyCandidate.other_content_id.in_(content_ids),
        )
    )

    for pair in pairs:
        for content_id in pair:
            counts[content_id] += 1

    return counts


def _has_file(item: RecordingItem, *, year: int | None, source_id: UUID | None) -> bool:
    return any(
        (year is None or file.year == year) and source_id in (None, file.source.id)
        for version in item.versions
        for file in version.files
    )


def _shared_folders(first: str, second: str) -> int:
    count = 0

    for left, right in zip(first.split("/")[:-1], second.split("/")[:-1], strict=False):
        if left != right:
            break

        count += 1

    return count
