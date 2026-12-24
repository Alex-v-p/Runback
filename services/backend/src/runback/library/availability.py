"""Whether a file can be opened right now, and whether lists may show it. Both are derived on reading:
nothing here is ever written to an entry.
"""

from typing import Any, Literal

from sqlalchemy import ColumnElement, String, and_, any_, case, cast, func, literal, or_, select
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

    # The order of rule 23, which `sources.availability` gives per file: what the owner left out, then
    # the place, then the file. A place that is away never reads as gone.
    return case(
        when(_is_left_out(), "excluded"),
        when((Source.health == "denied") | (health == "denied") | (Entry.access == "denied"), "no_access"),
        when(~Source.enabled | (Source.health == "offline") | (health == "offline"), "offline"),
        # A source as a whole is only "unknown" until its first check; its datasets say the rest.
        when((Source.health == "unverified") | health.in_(["unverified", "unknown"]), "not_checked"),
        when(Entry.presence == "missing", "missing"),
        when(Entry.stability == "growing", "growing"),
        when(Entry.access == "unreadable", "unreadable"),
        else_=literal("available", String),
    )


def _is_left_out() -> ColumnElement[bool]:
    """By itself, with its year, or with a folder above it."""
    folder = aliased(Entry, name="left_out_folder")
    # Read once for the whole query: the owner leaves out few folders.
    below_left_out = func.array(
        select(cast(folder.source_id, String) + "/" + folder.relative_path + "/")
        .where(folder.kind == "directory", folder.left_out_at.is_not(None))
        .scalar_subquery()
    )
    own_path = cast(Entry.source_id, String) + "/" + Entry.relative_path

    return or_(
        Entry.access == "excluded",
        Entry.left_out_at.is_not(None),
        func.coalesce(FolderDataset.left_out_at, Dataset.left_out_at).is_not(None),
        own_path.op("^@")(any_(below_left_out)),
    )


def removed_sources() -> Any:
    return select(Source.id).where(Source.removed_at.is_not(None)).scalar_subquery()


def is_hidden() -> ColumnElement[bool]:
    """ "Hidden by you". A source that is no longer used is a state of its own (rule 177)."""
    return Entry.hidden_at.is_not(None) & Entry.source_id.not_in(removed_sources())


def is_shown() -> ColumnElement[bool]:
    """In lists: not hidden, its source in use, and not set aside by an undone confirmation (D24).

    Written so that partial indexes on `hidden_at` apply.
    """
    return and_(
        Entry.hidden_at.is_(None),
        Entry.set_aside_at.is_(None),
        Entry.source_id.not_in(removed_sources()),
    )
