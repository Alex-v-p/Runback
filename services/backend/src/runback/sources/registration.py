"""Which folders are sources: the demo registers its own, the owner chooses the others."""

import re
import unicodedata
from dataclasses import dataclass
from pathlib import PurePosixPath
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from runback.activity.service import APP, OWNER, Actor, record
from runback.core import clock
from runback.core.config import Settings, get_settings
from runback.core.errors import Conflict, InvalidRequest, NotFound
from runback.core.ids import new_id
from runback.core.paths import UnsafePath, resolve_inside
from runback.demo.service import DEMO_SHARES
from runback.sources.contracts import RootState
from runback.sources.local import LocalFileSource
from runback.sources.models import Source, SourceOrigin
from runback.sources.observe import year_folders

WHOLE_FOLDER_NAME = "Recordings"

# `/view/files` and the like have a meaning of their own.
RESERVED_KEYS = {"files"}
KEY_LOCK = "runback.sources.key"


@dataclass(frozen=True)
class AvailableFolder:
    """A folder that this computer made visible to Runback. Its real address stays unknown to the app."""

    root_path: str
    display_name: str
    state: RootState
    year_folders: list[str]
    source_id: UUID | None
    # The owner removed it earlier; adding it again brings its files and marks back.
    was_removed: bool
    overlaps_with: list[str]


def register_demo_sources(db: Session, settings: Settings) -> list[Source]:
    """Adds the shares of the demo library once. One that the owner removed stays away."""
    if settings.mode != "demo":
        return []

    added: list[Source] = []

    for root in DEMO_SHARES[settings.demo_library].roots:
        if (settings.sources_root / root).is_dir():
            source = _insert(db, root, root, "demo")

            if source is not None:
                _record_added(db, source, APP)
                added.append(source)

    return added


def add_source(db: Session, root_path: str, display_name: str | None) -> Source:
    """Also brings back a source that was removed, with everything Runback knew about it."""
    root_path = root_path.strip("/")
    existing = _by_root(db, root_path)

    if existing is not None and existing.removed_at is None:
        raise Conflict("This folder is a source already.", code="source_exists")

    if not _is_folder(root_path):
        raise InvalidRequest("This folder is not visible to Runback.", code="folder_not_visible")

    overlaps = _overlapping(db, root_path)

    if overlaps:
        names = ", ".join(source.display_name for source in overlaps)
        raise Conflict(
            f"This folder shares files with {names}. Adding it would count them twice.",
            code="source_overlap",
        )

    if existing is not None:
        return restore_source(db, existing.id)

    source = _insert(db, root_path, display_name or _default_name(root_path), "configured")

    if source is None:
        raise Conflict("This folder is a source already.", code="source_exists")

    _record_added(db, source, OWNER)

    return source


def rename_source(db: Session, source_id: UUID, display_name: str) -> Source:
    source = get_source(db, source_id)
    before = source.display_name

    if display_name != before:
        source.display_name = display_name
        record(
            db,
            actor=OWNER,
            action="source.renamed",
            target_type="source",
            target_id=source.id,
            target_label=display_name,
            summary=f"Renamed the source {before} to {display_name}",
            changes={"display_name": {"before": before, "after": display_name}},
            source="sources",
        )

    return source


def remove_source(db: Session, source_id: UUID) -> Source:
    """Takes the source out of the lists. The files, and everything the owner made for them, stay."""
    source = get_source(db, source_id)

    if source.removed_at is None:
        source.removed_at = clock.now()
        record(
            db,
            actor=OWNER,
            action="source.removed",
            target_type="source",
            target_id=source.id,
            target_label=source.display_name,
            summary=f"Removed {source.display_name} from Runback. Its files were not touched",
            source="sources",
        )

    return source


def restore_source(db: Session, source_id: UUID) -> Source:
    source = get_source(db, source_id)

    if source.removed_at is None:
        return source

    overlaps = _overlapping(db, source.root_path)

    if overlaps:
        names = ", ".join(other.display_name for other in overlaps)
        raise Conflict(
            f"This folder shares files with {names}. Adding it would count them twice.",
            code="source_overlap",
        )

    source.removed_at = None
    record(
        db,
        actor=OWNER,
        action="source.restored",
        target_type="source",
        target_id=source.id,
        target_label=source.display_name,
        summary=f"Added {source.display_name} again",
        source="sources",
    )

    return source


def get_source(db: Session, source_id: UUID) -> Source:
    source = db.get(Source, source_id, with_for_update=True)

    if source is None:
        raise NotFound("This source does not exist.", code="source_not_found")

    return source


def available_folders(db: Session) -> list[AvailableFolder]:
    """The folders below the sources mount, and the mount itself when it holds years or files."""
    mount = LocalFileSource(get_settings().sources_root)
    listing = mount.list_directory("")
    folders = [
        entry.name
        for entry in listing.entries
        if entry.facts.kind == "directory" and not entry.name.startswith(".")
    ]
    has_own_files = any(
        entry.facts.kind == "file" and not entry.name.startswith(".") for entry in listing.entries
    )
    candidates = [""] if year_folders(listing) or has_own_files else []
    candidates += [name for name in sorted(folders) if _is_storable(name)]

    return [_describe(db, mount, root_path) for root_path in candidates]


def _describe(db: Session, mount: LocalFileSource, root_path: str) -> AvailableFolder:
    status = mount.check(root_path)
    existing = _by_root(db, root_path)
    is_listed = status.state in ("healthy", "unverified")

    return AvailableFolder(
        root_path=root_path,
        display_name=existing.display_name if existing else _default_name(root_path),
        state=status.state,
        year_folders=year_folders(mount.list_directory(root_path)) if is_listed else [],
        source_id=existing.id if existing else None,
        was_removed=existing is not None and existing.removed_at is not None,
        overlaps_with=[source.display_name for source in _overlapping(db, root_path)],
    )


def _overlapping(db: Session, root_path: str) -> list[Source]:
    """Other sources that show some of the same files, also when one folder is mounted twice."""
    others = db.scalars(
        select(Source)
        .where(Source.removed_at.is_(None), Source.root_path != root_path)
        .order_by(Source.display_name)
    ).all()
    folders = _folder_numbers(root_path)

    return [
        other
        for other in others
        if _is_inside(root_path, other.root_path)
        or _is_inside(other.root_path, root_path)
        or folders & _folder_numbers(other.root_path)
    ]


def _is_inside(path: str, folder: str) -> bool:
    return PurePosixPath(path).is_relative_to(PurePosixPath(folder))


def _folder_numbers(root_path: str) -> set[tuple[int, int]]:
    """Device and file number of the folder and its year folders: equal ones are the same folder."""
    mount = LocalFileSource(get_settings().sources_root)
    status = mount.check(root_path)

    if "inode" not in status.evidence:
        return set()

    numbers = {(status.evidence["device"], status.evidence["inode"])}
    numbers.update(
        (entry.facts.device, entry.facts.inode)
        for entry in mount.list_directory(root_path).entries
        if entry.facts.kind == "directory"
    )

    return numbers


def _is_folder(root_path: str) -> bool:
    try:
        return resolve_inside(get_settings().sources_root, root_path).is_dir()
    except (UnsafePath, OSError):
        return False


def _is_storable(name: str) -> bool:
    return name.isprintable()


def _by_root(db: Session, root_path: str) -> Source | None:
    return db.scalars(select(Source).where(Source.root_path == root_path)).one_or_none()


def _default_name(root_path: str) -> str:
    return PurePosixPath(root_path).name or WHOLE_FOLDER_NAME


def _insert(db: Session, root_path: str, display_name: str, origin: SourceOrigin) -> Source | None:
    """None when it exists. The API and the owner may add the same folder at the same moment."""
    # So that two sources with one name do not choose the same key.
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(KEY_LOCK, 0))))
    values = {
        "id": new_id(),
        "key": _new_key(db, display_name),
        "display_name": display_name,
        "root_path": root_path,
        "origin": origin,
    }

    return db.scalars(
        insert(Source)
        .values(values)
        .on_conflict_do_nothing(index_elements=[Source.root_path])
        .returning(Source)
    ).one_or_none()


def _new_key(db: Session, display_name: str) -> str:
    """What stands in addresses: made once from the first name, so a rename breaks no link.

    ASSUMPTION(sources-17): several other signs in a row become one dash, and accents are dropped.
    """
    keys = set(db.scalars(select(Source.key)))
    plain = unicodedata.normalize("NFKD", display_name).encode("ascii", "ignore").decode().lower()
    wanted = re.sub(r"[^a-z0-9]+", "-", plain).strip("-") or f"source-{len(keys) + 1}"
    key = wanted
    copy = 2

    while key in keys | RESERVED_KEYS:
        key = f"{wanted}-{copy}"
        copy += 1

    return key


def _record_added(db: Session, source: Source, actor: Actor) -> None:
    record(
        db,
        actor=actor,
        action="source.added",
        target_type="source",
        target_id=source.id,
        target_label=source.display_name,
        summary=f"Added the source {source.display_name}",
        source="sources",
    )
