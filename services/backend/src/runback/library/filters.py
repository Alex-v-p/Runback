"""The filters and orders that every list of files and folders shares: folders, games, search."""

from collections.abc import Sequence
from datetime import date, datetime, time, timedelta
from typing import Any, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import (
    ColumnElement,
    DateTime,
    Integer,
    Select,
    and_,
    case,
    cast,
    extract,
    false,
    func,
    or_,
    select,
)
from sqlalchemy.orm import Session

from runback.core.enums import MediaKind
from runback.core.errors import InvalidRequest, NotFound
from runback.documents.models import ImageInfo
from runback.games.models import GameAssignment, Recording, Rendition
from runback.library.availability import (
    Availability,
    FolderDataset,
    availability,
    folder_dataset_condition,
    is_hidden,
    is_shown,
)
from runback.library.game_titles import with_merged_games
from runback.library.inputs import Milliseconds
from runback.library.paging import (
    SortColumn,
    read_flag,
    read_integer,
    read_text,
)
from runback.media.models import MediaProbe
from runback.sources.models import Dataset, Entry, EntryKind, Source

SortKey = Literal["name", "path", "added", "modified", "recorded", "size", "duration"]
SortDirection = Literal["asc", "desc"]
Place = Literal["folder", "below"]
AnalysisState = Literal["analysed", "not_analysed"]


class ItemFilters(BaseModel):
    """Filters combine with "and"; several values of one filter combine with "or".

    An `..._unknown` flag adds the items whose value is not known, instead of leaving them out silently.
    """

    model_config = ConfigDict(extra="forbid")

    source_id: list[UUID] = Field(default_factory=list, max_length=50)
    folder_id: UUID | None = None
    game_id: list[UUID] = Field(default_factory=list, max_length=100)
    game_unknown: bool = Field(False, description="Files that no game is known for.")
    kind: EntryKind | None = None
    media_kind: list[MediaKind] = Field(default_factory=list, max_length=4)
    year: list[int] = Field(default_factory=list, max_length=100)
    year_unknown: bool = Field(False, description="No date, or an uncertain one.")
    recorded_from: date | None = Field(None, description="Local date, included.")
    recorded_to: date | None = Field(None, description="Local date, included.")
    min_duration_ms: Milliseconds | None = None
    max_duration_ms: Milliseconds | None = None
    duration_unknown: bool = Field(False, description="Videos of unknown length.")
    min_height: int | None = Field(None, ge=1, le=100_000)
    max_height: int | None = Field(None, ge=1, le=100_000)
    height_unknown: bool = Field(False, description="Videos and images of unknown resolution.")
    analysis: AnalysisState | None = Field(None, description="Whether AI looked at it.")
    availability: list[Availability] = Field(
        default_factory=list, max_length=8, description="Missing files are only listed when asked for."
    )
    hidden_only: bool = Field(False, description="Only what the owner hid, which other lists leave out.")

    @model_validator(mode="after")
    def _years_exist(self) -> Self:
        if any(not 1 <= year <= 9999 for year in self.year):
            raise ValueError("a year is out of range")

        return self


# ---------------------------------------------------------------- values that are not a plain column


def recorded_year() -> ColumnElement[int | None]:
    """The year of play. A date that was looked for but stayed uncertain is unknown, whatever the folder."""
    return case(
        (Recording.recorded_local.is_not(None), cast(extract("year", Recording.recorded_local), Integer)),
        (Recording.date_evidence.is_not(None), None),
        else_=func.coalesce(
            FolderDataset.year, Dataset.year, cast(extract("year", ImageInfo.taken_local), Integer)
        ),
    )


def recorded_moment() -> ColumnElement[datetime | None]:
    """For sorting: a year without a day counts as its first day."""
    first_day = func.make_timestamp(recorded_year(), 1, 1, 0, 0, 0, type_=DateTime(timezone=False))

    return func.coalesce(Recording.recorded_local, first_day)


def picture_height() -> ColumnElement[int | None]:
    return func.coalesce(MediaProbe.height, ImageInfo.height)


def join_library_facts[*Columns](statement: Select[*Columns]) -> Select[*Columns]:
    """Every fact about an entry that a list may use.

    All outer joins on a unique key: PostgreSQL drops the ones that a query does not use, and none
    can add or lose a row.
    """
    return (
        statement.select_from(Entry)
        .outerjoin(Source, Source.id == Entry.source_id)
        .outerjoin(Dataset, Dataset.id == Entry.dataset_id)
        .outerjoin(FolderDataset, folder_dataset_condition())
        .outerjoin(GameAssignment, GameAssignment.entry_id == Entry.id)
        .outerjoin(Rendition, Rendition.content_id == Entry.content_id)
        .outerjoin(Recording, Recording.id == Rendition.recording_id)
        .outerjoin(MediaProbe, MediaProbe.content_id == Entry.content_id)
        .outerjoin(ImageInfo, ImageInfo.content_id == Entry.content_id)
    )


# ---------------------------------------------------------------- conditions


def filter_conditions(
    db: Session, filters: ItemFilters, *, include_hidden: bool = False, include_missing: bool = False
) -> list[ColumnElement[bool]]:
    """Conditions for a query made with `join_library_facts`.

    Hidden files stay out unless they are what is asked for, or the list is their own folder
    (`include_hidden`). Missing files stay out unless asked for or `include_missing`.
    """
    conditions: list[ColumnElement[bool]] = [
        Entry.relative_path != "",
        # The second record of a file that turned out to be a known one.
        Entry.joined_into_id.is_(None),
    ]

    if filters.hidden_only:
        conditions.append(is_hidden())
    elif not include_hidden:
        conditions.append(is_shown())

    if filters.availability:
        conditions.append(availability().in_(filters.availability))

    if "missing" not in filters.availability and not include_missing:
        conditions.append(Entry.presence == "present")

    if filters.source_id:
        conditions.append(Entry.source_id.in_(filters.source_id))

    if filters.folder_id is not None:
        conditions.append(_is_below(find_folder(db, filters.folder_id)))

    if filters.kind is not None:
        conditions.append(Entry.kind == filters.kind)

    if filters.media_kind:
        conditions += [Entry.kind == "file", Entry.media_kind.in_(filters.media_kind)]

    conditions += _game_conditions(db, filters)
    conditions += _date_conditions(filters)
    conditions += _range_conditions(
        MediaProbe.duration_ms,
        filters.min_duration_ms,
        filters.max_duration_ms,
        unknown=(Entry.media_kind == "video") if filters.duration_unknown else None,
    )
    conditions += _range_conditions(
        picture_height(),
        filters.min_height,
        filters.max_height,
        unknown=Entry.media_kind.in_(["video", "image"]) if filters.height_unknown else None,
    )

    if filters.analysis is not None:
        # ASSUMPTION(M2): nothing is analysed by AI before the M2 analysis exists. It then joins here.
        conditions.append(Entry.kind == "file" if filters.analysis == "not_analysed" else false())

    return conditions


def find_folder(db: Session, folder_id: UUID) -> Entry:
    folder = db.get(Entry, folder_id)

    if folder is None or folder.kind != "directory":
        raise NotFound("This folder is not in the library.")

    return folder


def _is_below(folder: Entry) -> ColumnElement[bool]:
    same_source = Entry.source_id == folder.source_id

    if folder.relative_path == "":
        return same_source

    return same_source & Entry.relative_path.like(f"{escape_like(folder.relative_path)}/%")


def escape_like(value: str) -> str:
    """The value as literal text inside a LIKE pattern (a backslash is PostgreSQL's default escape)."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _game_conditions(db: Session, filters: ItemFilters) -> list[ColumnElement[bool]]:
    alternatives: list[ColumnElement[bool]] = []

    if filters.game_id:
        alternatives.append(GameAssignment.game_id.in_(with_merged_games(db, filters.game_id)))

    if filters.game_unknown:
        alternatives.append(and_(Entry.kind == "file", GameAssignment.game_id.is_(None)))

    return [or_(*alternatives)] if alternatives else []


def _date_conditions(filters: ItemFilters) -> list[ColumnElement[bool]]:
    alternatives: list[ColumnElement[bool]] = []

    if filters.year:
        alternatives.append(recorded_year().in_(filters.year))

    if filters.recorded_from is not None or filters.recorded_to is not None:
        # A date that is only a year or a month does not say on which day it was.
        in_range: list[ColumnElement[bool]] = [Recording.recorded_precision.in_(["day", "minute", "second"])]

        if filters.recorded_from is not None:
            in_range.append(Recording.recorded_local >= datetime.combine(filters.recorded_from, time.min))

        if filters.recorded_to is not None:
            in_range.append(Recording.recorded_local < _day_after(filters.recorded_to))

        alternatives.append(and_(*in_range))

    if filters.year_unknown:
        alternatives.append(and_(Entry.kind == "file", recorded_year().is_(None)))

    return [or_(*alternatives)] if alternatives else []


def _day_after(day: date) -> datetime:
    midnight = datetime.combine(day, time.min)

    return datetime.max if day == date.max else midnight + timedelta(days=1)


def _range_conditions(
    value: ColumnElement[Any] | Any,
    lowest: int | None,
    highest: int | None,
    unknown: ColumnElement[bool] | None,
) -> list[ColumnElement[bool]]:
    alternatives: list[ColumnElement[bool]] = []

    if lowest is not None or highest is not None:
        in_range = []

        if lowest is not None:
            in_range.append(value >= lowest)

        if highest is not None:
            in_range.append(value <= highest)

        alternatives.append(and_(*in_range))

    if unknown is not None:
        alternatives.append(and_(unknown, value.is_(None)))

    return [or_(*alternatives)] if alternatives else []


# ---------------------------------------------------------------- order


def sort_columns(sort: SortKey, direction: SortDirection, *, folders_first: bool = False) -> list[SortColumn]:
    """Items without the sorted value come last in both directions; the id settles every tie."""
    descending = direction == "desc"
    columns: list[SortColumn] = []

    def known(value: ColumnElement[Any] | Any, replacement: Any, read: Any) -> list[SortColumn]:
        return [
            SortColumn(value.is_(None), read_flag),
            SortColumn(func.coalesce(value, replacement), read, descending),
        ]

    if folders_first:
        columns.append(SortColumn(Entry.kind, read_text))

    match sort:
        case "name":
            columns.append(SortColumn(Entry.sort_key, read_text, descending))
        case "path":
            columns.append(SortColumn(Entry.relative_path, read_text, descending))
        case "added":
            columns.append(SortColumn(Entry.first_seen_at, datetime.fromisoformat, descending))
        case "modified":
            earliest = datetime.fromisoformat("0001-01-01T00:00:00+00:00")
            columns += known(Entry.modified_at, earliest, datetime.fromisoformat)
        case "recorded":
            columns += known(recorded_moment(), datetime.min, datetime.fromisoformat)
        case "size":
            columns += known(Entry.size_bytes, 0, read_integer)
        case "duration":
            columns += known(MediaProbe.duration_ms, 0, read_integer)

    columns.append(SortColumn(Entry.id, UUID, descending))

    return columns


def one_source(filters: ItemFilters) -> UUID:
    if len(filters.source_id) != 1:
        raise InvalidRequest("Choose one source or one folder to list.")

    return filters.source_id[0]


def entry_ids_that_match(db: Session, entry_ids: Sequence[UUID], filters: ItemFilters) -> set[UUID]:
    """For results that were found in another way, such as notes. Missing files count as matching."""
    if not entry_ids:
        return set()

    statement = join_library_facts(select(Entry.id)).where(
        Entry.id.in_(entry_ids), *filter_conditions(db, filters, include_missing=True)
    )

    return set(db.scalars(statement))
