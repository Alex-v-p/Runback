"""Sources and folders exactly as stored, and what is known about one item."""

from collections.abc import Iterable
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from runback.core.errors import InvalidRequest, NotFound
from runback.library.earlier_versions import EarlierVersion, find_earlier_versions
from runback.library.items import (
    FolderFacts,
    LibraryItem,
    SourceLabel,
    count_children,
    directly_in_source,
    load_item,
    load_items,
    with_folder_state,
)
from runback.library.locations import find_entries_of_contents
from runback.library.models import OpenedItem
from runback.sources.models import Dataset, Entry, Health, Source

# ---------------------------------------------------------------- what the API returns


class Totals(BaseModel):
    """Everything below a source or year folder that a scan has found. Hidden files are counted."""

    folders: int = 0
    files: int = 0
    hidden_files: int = 0
    missing_files: int = 0


class LibraryDataset(BaseModel):
    """A part of a source that can be offline on its own: a year folder, or the loose items."""

    id: UUID
    path: str
    display_name: str
    year: int | None
    folder_id: UUID | None = Field(description="Null for the loose items of a source.")
    health: Health
    health_detail: str | None
    last_seen_healthy_at: datetime | None
    last_complete_scan_at: datetime | None
    totals: Totals


class LibrarySource(BaseModel):
    id: UUID
    key: str
    display_name: str
    enabled: bool
    health: Health
    health_detail: str | None
    health_checked_at: datetime | None
    last_complete_scan_at: datetime | None
    top_level: FolderFacts
    totals: Totals
    datasets: list[LibraryDataset]


class Breadcrumb(BaseModel):
    id: UUID
    name: str
    path: str


class LibraryFolder(BaseModel):
    source: SourceLabel
    path: str
    item: LibraryItem | None = Field(description="Null for the top of a source.")
    parents: list[Breadcrumb] = Field(description="From the top of the source down, without the folder.")
    facts: FolderFacts
    last_complete_scan_at: datetime | None


class LibraryItemDetail(BaseModel):
    item: LibraryItem
    parents: list[Breadcrumb]
    same_file_elsewhere: list[LibraryItem] = Field(description="Other places with exactly the same bytes.")
    last_page: int | None = Field(description="The page of a PDF that was open last, in this version.")
    earlier_versions: list[EarlierVersion] = Field(
        description="Versions this file replaced, when the owner's work still belongs to them."
    )


# ---------------------------------------------------------------- sources


def list_sources(db: Session) -> list[LibrarySource]:
    sources = db.scalars(
        select(Source).where(Source.removed_at.is_(None)).order_by(Source.display_name, Source.id)
    ).all()
    datasets = db.scalars(
        select(Dataset)
        .where(Dataset.source_id.in_([source.id for source in sources]))
        .order_by(Dataset.relative_path)
    ).all()
    totals = _totals_by_dataset(db)
    folder_ids = _dataset_folders(db)
    result = []

    for source in sources:
        own_datasets = [dataset for dataset in datasets if dataset.source_id == source.id]
        result.append(
            LibrarySource(
                id=source.id,
                key=source.key,
                display_name=source.display_name,
                enabled=source.enabled,
                health=source.health,
                health_detail=source.health_detail,
                health_checked_at=source.health_checked_at,
                last_complete_scan_at=source.last_complete_scan_at,
                top_level=_source_facts(db, source),
                totals=_add_totals(totals.get(dataset.id, Totals()) for dataset in own_datasets),
                datasets=[
                    LibraryDataset(
                        id=dataset.id,
                        path=dataset.relative_path,
                        display_name=dataset.display_name,
                        year=dataset.year,
                        folder_id=folder_ids.get(dataset.id),
                        health=dataset.health,
                        health_detail=dataset.health_detail,
                        last_seen_healthy_at=dataset.last_seen_healthy_at,
                        last_complete_scan_at=dataset.last_complete_scan_at,
                        totals=totals.get(dataset.id, Totals()),
                    )
                    for dataset in own_datasets
                ],
            )
        )

    return result


def _totals_by_dataset(db: Session) -> dict[UUID, Totals]:
    present = Entry.presence == "present"
    is_file = Entry.kind == "file"
    statement = (
        select(
            Entry.dataset_id,
            func.count().filter(present, Entry.kind == "directory").label("folders"),
            func.count().filter(present, is_file).label("files"),
            func.count().filter(present, is_file, Entry.hidden_at.is_not(None)).label("hidden_files"),
            func.count().filter(~present, is_file).label("missing_files"),
        )
        .where(Entry.relative_path != "", Entry.joined_into_id.is_(None))
        .group_by(Entry.dataset_id)
    )

    return {
        row.dataset_id: Totals(
            folders=row.folders,
            files=row.files,
            hidden_files=row.hidden_files,
            missing_files=row.missing_files,
        )
        for row in db.execute(statement)
    }


def _add_totals(parts: Iterable[Totals]) -> Totals:
    total = Totals()

    for part in parts:
        total.folders += part.folders
        total.files += part.files
        total.hidden_files += part.hidden_files
        total.missing_files += part.missing_files

    return total


def _dataset_folders(db: Session) -> dict[UUID, UUID]:
    statement = select(Dataset.id, Entry.id).join(
        Entry,
        (Entry.source_id == Dataset.source_id)
        & (Entry.relative_path == Dataset.relative_path)
        & (Entry.presence == "present")
        & (Entry.kind == "directory"),
    )

    return dict(db.execute(statement.where(Dataset.relative_path != "")).all())


def _source_facts(db: Session, source: Source) -> FolderFacts:
    by_parent = count_children(db, directly_in_source(db, source.id))
    facts = next(iter(by_parent.values()), FolderFacts(state="empty"))

    if not source.enabled or source.health == "offline":
        return with_folder_state(facts, "offline")

    if source.health == "denied":
        return with_folder_state(facts, "no_access")

    if source.health in ("unverified", "unknown"):
        return with_folder_state(facts, "not_checked")

    return facts


# ---------------------------------------------------------------- one folder or item


def open_folder(db: Session, source_key: str, path: str) -> LibraryFolder:
    """The folder at a path. The path only selects a record: no file system is touched here."""
    source = db.scalar(select(Source).where(Source.key == source_key))

    if source is None:
        raise NotFound("This source is not in the library.")

    if path.startswith("/") or ".." in path.split("/"):
        raise InvalidRequest("This is not a folder inside the source.", code="unsafe_path")

    label = SourceLabel(id=source.id, key=source.key, display_name=source.display_name)
    path = path.rstrip("/")

    if path == "":
        return LibraryFolder(
            source=label,
            path="",
            item=None,
            parents=[],
            facts=_source_facts(db, source),
            last_complete_scan_at=source.last_complete_scan_at,
        )

    entry = db.scalar(
        select(Entry)
        .where(Entry.source_id == source.id, Entry.relative_path == path, Entry.kind == "directory")
        # A path can also be the last known place of folders that are gone.
        .order_by(Entry.presence.desc(), Entry.last_seen_at.desc())
        .limit(1)
    )

    if entry is None:
        raise NotFound("This folder is not in the library.")

    item = load_item(db, entry.id)

    return LibraryFolder(
        source=label,
        path=path,
        item=item,
        parents=find_parents(db, entry.parent_id),
        facts=item.folder or FolderFacts(state="empty"),
        last_complete_scan_at=_last_complete_scan(db, entry),
    )


def _last_complete_scan(db: Session, entry: Entry) -> datetime | None:
    # A year folder is listed in its parent's dataset but scanned as its own.
    own_dataset = db.scalar(
        select(Dataset).where(
            Dataset.source_id == entry.source_id, Dataset.relative_path == entry.relative_path
        )
    )
    dataset = own_dataset or db.get_one(Dataset, entry.dataset_id)

    return dataset.last_complete_scan_at


def find_parents(db: Session, parent_id: UUID | None) -> list[Breadcrumb]:
    chain = (
        select(Entry.id, Entry.parent_id, Entry.name, Entry.relative_path, Entry.depth)
        .where(Entry.id == parent_id)
        .cte("parents", recursive=True)
    )
    chain = chain.union(
        select(Entry.id, Entry.parent_id, Entry.name, Entry.relative_path, Entry.depth).join(
            chain, Entry.id == chain.c.parent_id
        )
    )
    rows = db.execute(select(chain).where(chain.c.relative_path != "").order_by(chain.c.depth))

    return [Breadcrumb(id=row.id, name=row.name, path=row.relative_path) for row in rows]


def open_item(db: Session, entry_id: UUID) -> LibraryItemDetail:
    item = load_item(db, entry_id)
    elsewhere: list[UUID] = []

    if item.content_id is not None:
        places = find_entries_of_contents(db, [item.content_id])[item.content_id]
        elsewhere = [place.id for place in places if place.shown and place.present and place.id != item.id]

    return LibraryItemDetail(
        item=item,
        parents=find_parents(db, item.parent_id),
        same_file_elsewhere=load_items(db, elsewhere),
        last_page=_last_page(db, item),
        earlier_versions=find_earlier_versions(db, entry_id, item.content_id),
    )


def _last_page(db: Session, item: LibraryItem) -> int | None:
    opened = db.get(OpenedItem, item.id)
    position = (opened.position if opened else None) or {}

    # A page of an earlier version may hold something else in this one.
    if position.get("content_id") != str(item.content_id):
        return None

    page_number = position.get("page_number")

    return page_number if isinstance(page_number, int) else None
