"""Files and folders as lists show them, and the list pages themselves.

A list first finds the ids of one page, then loads what is shown about them. That keeps the query
that has to look at the whole library small.
"""

from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session

from runback.core.enums import MediaKind, Origin
from runback.core.errors import NotFound
from runback.core.pagination import Page
from runback.documents.models import DocumentInfo, ImageInfo
from runback.games.models import DateOrigin, DatePrecision, GameAssignment, Recording
from runback.library.availability import Availability, availability, removed_sources
from runback.library.filters import (
    ItemFilters,
    Place,
    SortDirection,
    SortKey,
    filter_conditions,
    find_folder,
    join_library_facts,
    one_source,
    recorded_year,
    sort_columns,
)
from runback.library.game_titles import current_games
from runback.library.paging import SortColumn, after, make_cursor, ordering, read_cursor
from runback.media.models import DerivedAsset, MediaProbe
from runback.sources.models import Entry, EntryKind, Source

ContentState = Literal["pending", "ok", "partial", "failed", "locked", "damaged", "unparsed", "unsupported"]
FolderState = Literal["has_items", "empty", "excluded", "no_access", "unreachable", "not_checked", "missing"]

FOLDER_STATE_BY_AVAILABILITY: dict[Availability, FolderState] = {
    "excluded": "excluded",
    "no_access": "no_access",
    "unreadable": "no_access",
    "offline": "unreachable",
    "not_checked": "not_checked",
    "missing": "missing",
}


# ---------------------------------------------------------------- what the API returns


class SourceLabel(BaseModel):
    id: UUID
    key: str
    display_name: str


class ItemGame(BaseModel):
    id: UUID
    title: str
    origin: Origin = Field(description="`suggested` until the owner sets or confirms it.")
    confidence: float | None
    reason: str


class RecordedDate(BaseModel):
    """`local` is a date and time as written in the evidence, without a time zone."""

    local: datetime
    precision: DatePrecision
    origin: DateOrigin | None


class FolderFacts(BaseModel):
    """Counts of what is directly in the folder. Files the owner hid are in `files` and its parts."""

    state: FolderState
    folders: int = 0
    files: int = 0
    videos: int = 0
    images: int = 0
    pdfs: int = 0
    other_files: int = 0
    hidden_files: int = 0
    missing_files: int = Field(0, description="Gone after a complete scan; not part of `files`.")


class LibraryItem(BaseModel):
    id: UUID
    kind: EntryKind
    name: str
    path: str = Field(description="Relative to the source, exactly as stored.")
    parent_id: UUID | None = Field(description="Null when the item is at the top of its source.")
    source: SourceLabel
    media_kind: MediaKind | None
    extension: str | None
    size_bytes: int | None
    modified_at: datetime | None = Field(description="A file system time, not the date of play.")
    first_seen_at: datetime
    last_seen_at: datetime
    availability: Availability
    hidden: bool
    content_id: UUID | None
    content_state: ContentState | None = Field(description="Null for folders.")
    recording_id: UUID | None = Field(description="Every video has one, also without a known game.")
    recorded: RecordedDate | None
    year: int | None = Field(description="Null when no year is known or the dates disagree.")
    duration_ms: int | None
    width: int | None
    height: int | None
    page_count: int | None
    game: ItemGame | None
    thumbnail_asset_id: UUID | None
    folder: FolderFacts | None


class ItemPage(Page[LibraryItem]):
    pass


class ItemListQuery(ItemFilters):
    within: Place = Field(
        "below",
        description="`folder`: only what is directly in the folder, or at the top of the one source. "
        "This is the one list that also shows hidden files, marked as such.",
    )
    sort: SortKey = "name"
    direction: SortDirection = "asc"
    limit: Annotated[int, Field(ge=1, le=200)] = 50
    cursor: Annotated[str | None, Field(max_length=8192)] = None
    with_total: bool = False


# ---------------------------------------------------------------- lists


def list_items(db: Session, query: ItemListQuery) -> ItemPage:
    in_folder = query.within == "folder"
    filters = query

    if in_folder:
        place = _directly_in(db, query)
        # The folder is an exact place already; leaving it out saves the path comparison.
        filters = query.model_copy(update={"folder_id": None})
        conditions = [place, *filter_conditions(db, filters, include_hidden=True)]
    else:
        conditions = filter_conditions(db, filters)

    columns = sort_columns(query.sort, query.direction, folders_first=in_folder)
    list_name = f"items:{query.within}:{query.sort}:{query.direction}"
    ids, next_cursor = page_of_ids(db, conditions, columns, list_name, query.limit, query.cursor)
    total = count_items(db, conditions) if query.with_total else None

    return ItemPage(items=load_items(db, ids), next_cursor=next_cursor, total=total)


def _directly_in(db: Session, query: ItemListQuery) -> ColumnElement[bool]:
    if query.folder_id is not None:
        return Entry.parent_id == find_folder(db, query.folder_id).id

    return directly_in_source(db, one_source(query))


def directly_in_source(db: Session, source_id: UUID) -> ColumnElement[bool]:
    """The top level of a source, whether or not the scanner keeps an entry for the root itself."""
    root_id = db.scalar(
        select(Entry.id).where(
            Entry.source_id == source_id, Entry.relative_path == "", Entry.presence == "present"
        )
    )

    if root_id is not None:
        return Entry.parent_id == root_id

    return (Entry.source_id == source_id) & Entry.parent_id.is_(None)


def page_of_ids(
    db: Session,
    conditions: Sequence[ColumnElement[bool]],
    columns: Sequence[SortColumn],
    list_name: str,
    limit: int,
    cursor: str | None,
) -> tuple[list[UUID], str | None]:
    """One page of entry ids. The last sort column must be the entry id."""
    statement = join_library_facts(select(*(column.expression for column in columns))).where(*conditions)

    if cursor is not None:
        statement = statement.where(after(columns, read_cursor(list_name, columns, cursor)))

    rows = db.execute(statement.order_by(*ordering(columns)).limit(limit + 1)).all()
    page = rows[:limit]
    next_cursor = make_cursor(list_name, page[-1]) if len(rows) > limit else None

    return [row[-1] for row in page], next_cursor


def count_items(db: Session, conditions: Sequence[ColumnElement[bool]]) -> int:
    return db.scalar(join_library_facts(select(func.count(Entry.id))).where(*conditions)) or 0


# ---------------------------------------------------------------- loading


def load_item(db: Session, entry_id: UUID) -> LibraryItem:
    items = load_items(db, [entry_id])

    if not items:
        raise NotFound("This file or folder is not in the library.")

    return items[0]


def load_items(db: Session, entry_ids: Sequence[UUID]) -> list[LibraryItem]:
    """In the given order. Hidden and missing files too: a direct link still opens them."""
    if not entry_ids:
        return []

    statement = (
        join_library_facts(
            select(
                Entry,
                Source,
                Recording,
                MediaProbe,
                ImageInfo,
                DocumentInfo,
                GameAssignment,
                availability().label("availability"),
                # A file of a stopped source keeps the mark until `LibraryItem` says why it is out of use.
                (Entry.hidden_at.is_not(None) | Entry.source_id.in_(removed_sources())).label("hidden"),
                recorded_year().label("year"),
            )
        )
        .outerjoin(DocumentInfo, DocumentInfo.content_id == Entry.content_id)
        .where(Entry.id.in_(entry_ids))
    )
    rows = {row.Entry.id: row for row in db.execute(statement)}

    folder_ids = [row.Entry.id for row in rows.values() if row.Entry.kind == "directory"]
    counts = count_children(db, Entry.parent_id.in_(folder_ids)) if folder_ids else {}
    games = current_games(db, (row.GameAssignment.game_id for row in rows.values() if row.GameAssignment))
    thumbnails = _find_thumbnails(db, (row.Entry.content_id for row in rows.values()))

    return [_to_item(rows[entry_id], counts, games, thumbnails) for entry_id in entry_ids if entry_id in rows]


def count_children(db: Session, condition: ColumnElement[bool]) -> dict[UUID | None, FolderFacts]:
    """By parent. The state is that of a folder that can be read."""
    present = Entry.presence == "present"
    is_file = present & (Entry.kind == "file")
    hidden = Entry.hidden_at.is_not(None) | Entry.source_id.in_(removed_sources())

    def count(rows: ColumnElement[bool]) -> ColumnElement[int]:
        return func.count().filter(rows)

    statement = (
        select(
            Entry.parent_id,
            count(present & (Entry.kind == "directory")).label("folders"),
            count(is_file).label("files"),
            count(is_file & (Entry.media_kind == "video")).label("videos"),
            count(is_file & (Entry.media_kind == "image")).label("images"),
            count(is_file & (Entry.media_kind == "pdf")).label("pdfs"),
            count(is_file & (func.coalesce(Entry.media_kind, "other") == "other")).label("other_files"),
            count(is_file & hidden).label("hidden_files"),
            count((Entry.presence == "missing") & (Entry.kind == "file")).label("missing_files"),
        )
        .where(condition, Entry.joined_into_id.is_(None))
        .group_by(Entry.parent_id)
    )
    facts: dict[UUID | None, FolderFacts] = {}

    for row in db.execute(statement):
        values = dict(row._mapping)
        parent_id = values.pop("parent_id")
        state: FolderState = "has_items" if row.folders or row.files else "empty"
        facts[parent_id] = FolderFacts(state=state, **values)

    return facts


def _find_thumbnails(db: Session, content_ids: Iterable[UUID | None]) -> dict[UUID, UUID]:
    wanted = {content_id for content_id in content_ids if content_id is not None}

    if not wanted:
        return {}

    statement = (
        select(DerivedAsset.content_id, DerivedAsset.id)
        .where(
            DerivedAsset.content_id.in_(wanted),
            DerivedAsset.kind == "thumbnail",
            DerivedAsset.state == "ready",
        )
        # The newest one wins: dict() keeps the last value of a key.
        .order_by(DerivedAsset.id)
    )

    return dict(db.execute(statement).all())


def _to_item(
    row: Any, counts: dict[UUID | None, FolderFacts], games: dict[UUID, Any], thumbnails: dict[UUID, UUID]
) -> LibraryItem:
    entry: Entry = row.Entry
    probe: MediaProbe | None = row.MediaProbe
    image: ImageInfo | None = row.ImageInfo
    document: DocumentInfo | None = row.DocumentInfo
    recording: Recording | None = row.Recording
    picture = probe or image

    return LibraryItem(
        id=entry.id,
        kind=entry.kind,
        name=entry.name,
        path=entry.relative_path,
        parent_id=entry.parent_id,
        source=SourceLabel(id=row.Source.id, key=row.Source.key, display_name=row.Source.display_name),
        media_kind=entry.media_kind,
        extension=entry.extension,
        size_bytes=entry.size_bytes,
        modified_at=entry.modified_at,
        first_seen_at=entry.first_seen_at,
        last_seen_at=entry.last_seen_at,
        availability=row.availability,
        hidden=row.hidden,
        content_id=entry.content_id,
        content_state=_content_state(entry, probe, image, document),
        recording_id=recording.id if recording else None,
        recorded=_recorded_date(recording),
        year=row.year,
        duration_ms=probe.duration_ms if probe else None,
        width=picture.width if picture else None,
        height=picture.height if picture else None,
        page_count=document.page_count if document else None,
        game=_item_game(row.GameAssignment, games),
        thumbnail_asset_id=thumbnails.get(entry.content_id) if entry.content_id else None,
        folder=_folder_facts(entry, row.availability, counts),
    )


def _content_state(
    entry: Entry, probe: MediaProbe | None, image: ImageInfo | None, document: DocumentInfo | None
) -> ContentState | None:
    if entry.kind == "directory":
        return None

    match entry.media_kind:
        case "video":
            return probe.state if probe else "pending"
        case "image":
            return image.state if image else "pending"
        case "pdf":
            return document.state if document else "pending"
        case _:
            return "unsupported"


def _recorded_date(recording: Recording | None) -> RecordedDate | None:
    if recording is None or recording.recorded_local is None:
        return None

    return RecordedDate(
        local=recording.recorded_local,
        # Without a stated precision, only the year is certain enough to show.
        precision=recording.recorded_precision or "year",
        origin=recording.recorded_origin,
    )


def _item_game(assignment: GameAssignment | None, games: dict[UUID, Any]) -> ItemGame | None:
    if assignment is None or assignment.game_id is None:
        return None

    game = games[assignment.game_id]

    return ItemGame(
        id=game.id,
        title=game.title,
        origin=assignment.origin,
        confidence=assignment.confidence,
        reason=assignment.reason,
    )


def _folder_facts(
    entry: Entry, folder_availability: Availability, counts: dict[UUID | None, FolderFacts]
) -> FolderFacts | None:
    if entry.kind == "file":
        return None

    return with_folder_state(counts.get(entry.id, FolderFacts(state="empty")), folder_availability)


def with_folder_state(facts: FolderFacts, folder_availability: Availability) -> FolderFacts:
    """A folder that cannot be read is not called empty, whatever is known about what is in it."""
    state = FOLDER_STATE_BY_AVAILABILITY.get(folder_availability, facts.state)

    return facts.model_copy(update={"state": state})
