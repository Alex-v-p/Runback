"""Whether a file can be opened right now, and whether lists may show it. Both are derived on reading:
nothing here is ever written to an entry.
"""

from typing import Any, Literal

from sqlalchemy import ColumnElement, String, and_, case, func, literal, select
from sqlalchemy.orm import aliased

from runback.sources.models import Dataset, Entry, Source

Availability = Literal[
    "available",
    "offline",
    "no_access",
    "excluded",
    "unreadable",
    "not_checked",
    "growing",
    "missing",
]

# A year folder is listed in its parent, but its health is that of the dataset it is the root of.
FolderDataset = aliased(Dataset, name="folder_dataset")


def folder_dataset_condition() -> ColumnElement[bool]:
    return and_(
        Entry.kind == "directory",
        FolderDataset.source_id == Entry.source_id,
        FolderDataset.relative_path == Entry.relative_path,
    )


def availability() -> ColumnElement[str]:
    """Needs `Source`, `Dataset` and an outer join to `FolderDataset` in the query."""
    health = func.coalesce(FolderDataset.health, Dataset.health)

    def when(condition: ColumnElement[bool], state: Availability) -> tuple[Any, Any]:
        return condition, literal(state, String)

    return case(
        # First: a complete scan confirmed it, which stays true when the source goes away.
        when(Entry.presence == "missing", "missing"),
        when(~Source.enabled | (Source.health == "offline") | (health == "offline"), "offline"),
        when((Source.health == "denied") | (health == "denied") | (Entry.access == "denied"), "no_access"),
        when(Entry.access == "excluded", "excluded"),
        when(Entry.access == "unreadable", "unreadable"),
        # A source as a whole is only "unknown" until its first check; its datasets say the rest.
        when((Source.health == "unverified") | health.in_(["unverified", "unknown"]), "not_checked"),
        when(Entry.stability == "growing", "growing"),
        else_=literal("available", String),
    )


def removed_sources() -> Any:
    return select(Source.id).where(Source.removed_at.is_not(None)).scalar_subquery()


def is_hidden() -> ColumnElement[bool]:
    """Hidden by the owner, one by one or by removing the whole source."""
    return Entry.hidden_at.is_not(None) | Entry.source_id.in_(removed_sources())


def is_shown() -> ColumnElement[bool]:
    """The opposite of `is_hidden`, written so that partial indexes on `hidden_at` apply."""
    return Entry.hidden_at.is_(None) & Entry.source_id.not_in(removed_sources())
