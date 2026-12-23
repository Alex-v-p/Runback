"""Hiding files from the library. The files themselves, and what the owner made for them, stay."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.activity.service import OWNER, record
from runback.core import clock
from runback.core.errors import NotFound
from runback.sources.models import Entry


def set_hidden(db: Session, entry_ids: list[UUID], hidden: bool) -> list[Entry]:
    """One event with the files below it. Files that are in that state already stay out of it."""
    wanted = set(entry_ids)
    entries = list(
        db.scalars(
            select(Entry)
            .where(Entry.id.in_(wanted), Entry.kind == "file", Entry.joined_into_id.is_(None))
            .order_by(Entry.id)
            .with_for_update()
        )
    )

    if len(entries) != len(wanted):
        raise NotFound("One of these files does not exist. Nothing was changed.", code="file_not_found")

    changed = [entry for entry in entries if (entry.hidden_at is not None) != hidden]

    if not changed:
        return entries

    now = clock.now()
    action = "file.hidden" if hidden else "file.shown"
    verb = "Hid" if hidden else "Showed"

    for entry in changed:
        entry.hidden_at = now if hidden else None

    if len(changed) == 1:
        _record(db, changed[0], action, f"{verb} {changed[0].name}", None)
        return entries

    parent = record(
        db,
        actor=OWNER,
        action=action,
        target_type="library",
        summary=f"{verb} {len(changed)} files",
        source="sources",
    )

    for entry in changed:
        _record(db, entry, action, f"{verb} {entry.name}", parent.id)

    return entries


def _record(db: Session, entry: Entry, action: str, summary: str, parent_event_id: UUID | None) -> None:
    record(
        db,
        actor=OWNER,
        action=action,
        target_type="entry",
        target_id=entry.id,
        target_label=entry.name,
        summary=summary,
        source="sources",
        parent_event_id=parent_event_id,
    )
