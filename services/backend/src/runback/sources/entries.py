"""Changing one entry: where it is, which bytes it holds, and whether it is there."""

import os
from collections.abc import Mapping
from dataclasses import dataclass, fields
from datetime import datetime
from typing import Any, Self
from uuid import UUID

from sqlalchemy import exists, select, text
from sqlalchemy.orm import Session

from runback.core.db import Json
from runback.core.enums import MediaKind
from runback.core.names import name_key, natural_sort_key
from runback.core.paths import storable_path
from runback.sources.fingerprints import Fingerprint
from runback.sources.kinds import extension_of, media_kind_of
from runback.sources.models import Content, Entry, EntryContent
from runback.sources.observe import ObservedItem


@dataclass(frozen=True)
class Location:
    """Everything about an entry that belongs to the place, not to the file that is there."""

    source_id: UUID
    dataset_id: UUID
    name: str
    relative_path: str
    path_bytes: bytes | None
    name_key: str
    sort_key: str
    depth: int
    extension: str | None
    size_bytes: int | None
    modified_at: datetime | None
    file_identity: Json | None
    media_kind: MediaKind | None

    @classmethod
    def of(cls, entry: Entry) -> Self:
        return cls(**{field.name: getattr(entry, field.name) for field in fields(cls)})

    @classmethod
    def observed(cls, source_id: UUID, dataset_id: UUID, item: ObservedItem, root_name: str) -> Self:
        path, path_bytes = storable_path(item.raw_path)
        raw_name = item.raw_name or root_name
        name = storable_path(raw_name)[0]
        is_file = item.kind == "file"

        return cls(
            source_id=source_id,
            dataset_id=dataset_id,
            name=name,
            relative_path=path,
            path_bytes=path_bytes,
            name_key=name_key(raw_name),
            sort_key=natural_sort_key(raw_name),
            depth=0 if path == "" else path.count("/") + 1,
            extension=extension_of(name) if is_file else None,
            media_kind=media_kind_of(name) if is_file else None,
            **observed_facts(item),
        )

    def apply_to(self, entry: Entry) -> None:
        for field in fields(self):
            set_if_changed(entry, field.name, getattr(self, field.name))

    def to_json(self) -> Json:
        """For undoing a decision."""
        values: Json = {field.name: getattr(self, field.name) for field in fields(self)}
        values["path_bytes"] = None if self.path_bytes is None else self.path_bytes.hex()
        values["source_id"] = str(self.source_id)
        values["dataset_id"] = str(self.dataset_id)
        values["modified_at"] = None if self.modified_at is None else self.modified_at.isoformat()

        return values

    @classmethod
    def from_json(cls, saved: Mapping[str, Any]) -> Self:
        values = dict(saved)
        values["path_bytes"] = None if saved["path_bytes"] is None else bytes.fromhex(saved["path_bytes"])
        values["source_id"] = UUID(saved["source_id"])
        values["dataset_id"] = UUID(saved["dataset_id"])
        values["modified_at"] = (
            None if saved["modified_at"] is None else datetime.fromisoformat(saved["modified_at"])
        )

        return cls(**values)


def set_if_changed(entry: Entry, name: str, value: object) -> None:
    """Assigning an equal JSON value would still write the row."""
    if getattr(entry, name) != value:
        setattr(entry, name, value)


def observed_facts(item: ObservedItem) -> dict[str, Any]:
    """A folder's own size and time say nothing about what is in it, so they are left out."""
    facts = item.facts

    if facts is None:
        return {"size_bytes": None, "modified_at": None, "file_identity": None}

    return {
        "size_bytes": facts.size_bytes if item.kind == "file" else None,
        "modified_at": facts.modified_at,
        "file_identity": {"device": facts.device, "inode": facts.inode},
    }


def real_path(entry: Entry) -> str:
    """The path that opens the file, also when `relative_path` is an escaped form of it."""
    return entry.relative_path if entry.path_bytes is None else os.fsdecode(entry.path_bytes)


def mark_missing(entry: Entry, now: datetime) -> None:
    entry.presence = "missing"
    entry.missing_since = now


def mark_present(entry: Entry) -> None:
    entry.presence = "present"
    entry.missing_since = None


def find_or_create_content(db: Session, fingerprint: Fingerprint, media_kind: MediaKind) -> Content:
    """Only a full fingerprint proves equal bytes. Files with equal samples get a content each."""
    if fingerprint.kind == "full":
        content = db.scalars(
            select(Content).where(
                Content.fingerprint_kind == "full",
                Content.size_bytes == fingerprint.size_bytes,
                Content.fingerprint == fingerprint.value,
            )
        ).one_or_none()

        if content is not None:
            if content.media_kind == "other":
                # First seen under a name without a known ending.
                content.media_kind = media_kind

            return content

    content = Content(
        media_kind=media_kind,
        size_bytes=fingerprint.size_bytes,
        fingerprint=fingerprint.value,
        fingerprint_kind=fingerprint.kind,
        sha256=fingerprint.value if fingerprint.kind == "full" else None,
    )
    db.add(content)
    db.flush()

    return content


def fingerprint_of_content(content: Content) -> Fingerprint:
    return Fingerprint(content.size_bytes, content.fingerprint_kind, content.fingerprint)


def last_content(db: Session, entry: Entry) -> tuple[EntryContent, Content] | None:
    """The bytes the entry held most recently, also when it holds none it is known by right now."""
    row = db.execute(
        select(EntryContent, Content)
        .join(Content, Content.id == EntryContent.content_id)
        .where(EntryContent.entry_id == entry.id)
        .order_by(EntryContent.valid_from.desc(), EntryContent.id.desc())
        .limit(1)
    ).one_or_none()

    return None if row is None else (row[0], row[1])


def held_content(db: Session, entry_id: UUID) -> bool:
    """Whether the bytes of this file were ever known."""
    return db.scalar(select(exists().where(EntryContent.entry_id == entry_id))) is True


def forget_content(db: Session, entry: Entry, now: datetime) -> None:
    """The file is being written over: it no longer shows what it did, and not yet what it will."""
    previous = last_content(db, entry)

    if previous is not None and previous[0].valid_to is None:
        previous[0].valid_to = now

    entry.content_id = None


def assign_content(
    db: Session, entry: Entry, fingerprint: Fingerprint, now: datetime
) -> tuple[Content, bool]:
    """Links the entry to its bytes, and tells whether they replaced other ones.

    What the owner made for the earlier bytes stays on them (`versions.carry_over` moves it).
    """
    assert entry.media_kind is not None
    previous = last_content(db, entry)

    if previous is not None and fingerprint_of_content(previous[1]) == fingerprint:
        interval, content = previous
        interval.valid_to = None
        entry.content_id = content.id

        if content.media_kind == "other":
            content.media_kind = entry.media_kind

        return content, False

    content = find_or_create_content(db, fingerprint, entry.media_kind)

    if previous is not None and previous[0].valid_to is None:
        previous[0].valid_to = now

    db.add(
        EntryContent(
            entry_id=entry.id,
            content_id=content.id,
            valid_from=now,
            reason="first_seen" if previous is None else "replaced",
        )
    )
    entry.content_id = content.id

    return content, previous is not None


def link_parents(db: Session) -> None:
    """Points every present entry at the folder that holds its path now.

    Entries that are gone keep the folder they were last in.
    """
    db.flush()
    db.execute(
        text(
            """
            UPDATE entry AS child SET parent_id = folder.id
            FROM entry AS folder
            WHERE child.presence = 'present' AND child.relative_path <> ''
              AND folder.presence = 'present' AND folder.kind = 'directory'
              AND folder.source_id = child.source_id
              AND folder.relative_path = regexp_replace(child.relative_path, '/?[^/]*$', '')
              AND child.parent_id IS DISTINCT FROM folder.id
            """
        )
    )

    for loaded in db.identity_map.values():
        if isinstance(loaded, Entry):
            db.expire(loaded, ["parent_id"])
