"""Whether a file can be opened right now, and whether lists may show it. Both are derived on reading:
nothing here is ever written to an entry.
"""

from typing import Any, Literal

from sqlalchemy import ColumnElement, String, and_, any_, case, cast, exists, func, literal, or_, select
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

    is_left_out = or_(
        Entry.access == "excluded",
        Entry.left_out_at.is_not(None),
        func.coalesce(FolderDataset.left_out_at, Dataset.left_out_at).is_not(None),
    )
    folder = aliased(Entry, name="marked_folder")
    is_refusing = folder.presence == "present"
    # A read error counts from folders inside the dataset that was checked, not from above it.
    dataset_path = func.coalesce(FolderDataset.relative_path, Dataset.relative_path)

    # The order of rule 23, which `sources.availability` gives per file: what the owner switched off,
    # then the place, then the file. A place that is away never reads as gone.
    return case(
        # A source that is no longer used never counts as available.
        when(
            Source.removed_at.is_not(None)
            | is_left_out
            | _is_below(folder, folder.left_out_at.is_not(None) | (folder.access == "excluded")),
            "excluded",
        ),
        when(
            (Source.health == "denied")
            | (health == "denied")
            | (Entry.access == "denied")
            | _is_below(folder, is_refusing & (folder.access == "denied"), inside=dataset_path),
            "no_access",
        ),
        when(
            ~Source.enabled
            | (Source.health == "offline")
            | (health == "offline")
            | _is_below(folder, is_refusing & (folder.access == "unreadable"), inside=dataset_path),
            "offline",
        ),
        # A source as a whole is only "unknown" until its first check; its datasets say the rest.
        when((Source.health == "unverified") | health.in_(["unverified", "unknown"]), "not_checked"),
        when(Entry.presence == "missing", "missing"),
        when(Entry.stability == "growing", "growing"),
        when(Entry.access == "unreadable", "unreadable"),
        # Its bytes are not known: new, or replaced and not looked at.
        when((Entry.kind == "file") & Entry.content_id.is_(None), "not_checked"),
        else_=literal("available", String),
    )


def _is_below(
    folder: Any, is_marked: ColumnElement[bool], *, inside: ColumnElement[str] | None = None
) -> ColumnElement[bool]:
    """Whether a folder above the entry has the mark. `inside`: only folders from this path down count."""
    # An array, so that PostgreSQL reads the folders once for the whole query. Few are marked.
    marked = func.array(
        select(_path_prefix(folder.source_id, folder.relative_path))
        .where(folder.kind == "directory", folder.joined_into_id.is_(None), is_marked)
        .scalar_subquery()
    )
    own_path = cast(Entry.source_id, String) + "/" + Entry.relative_path

    is_below: ColumnElement[bool]

    if inside is None:
        is_below = own_path.op("^@")(any_(marked))
    else:
        prefix = func.unnest(marked).column_valued()
        is_below = exists().where(
            own_path.op("^@")(prefix), prefix.op("^@")(_path_prefix(Entry.source_id, inside))
        )

    # The top of a source is not below itself.
    return (Entry.relative_path != "") & is_below


def _path_prefix(source_id: Any, path: Any) -> ColumnElement[str]:
    """What the paths below a folder start with, the source included. '' is the top of the source."""
    return case((path == "", cast(source_id, String) + "/"), else_=cast(source_id, String) + "/" + path + "/")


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
