"""The lines about one thing: `about=game:<id>`, `file:`, `playthrough:`, `search:`, `rule:`,
`source:<key>`, `year:<key>/<year>` and `folder:<key>/<path>` (rule 89).

A line counts when the thing was part of it then (`context`), or belongs to it now.
"""

from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, Text, and_, cast, false, func, or_, select

from runback.activity.models import ActivityEvent
from runback.core.errors import InvalidRequest
from runback.games.models import Recording, Rendition
from runback.sources.models import Entry, Source


def condition(event: type[ActivityEvent], about: str) -> ColumnElement[bool]:
    kind, _, value = about.partition(":")

    match kind:
        case "game":
            return _game(event, _id(value))
        case "file":
            return _file(event, _id(value))
        case "playthrough":
            item = str(_id(value))

            return or_(
                _target(event, "playthrough", item),
                _context(event, {"playthrough": {"id": item}}),
                # Recordings put in, taken out or moved name it among their names of then.
                func.coalesce(event.facts["names"].has_key(f"playthrough:{item}"), false()),
            )
        case "search":
            return _target(event, "saved_search", str(_id(value)))
        case "rule":
            item = str(_id(value))

            return or_(
                _target(event, "game_rule", item),
                func.coalesce(event.changes.has_key(f"game_rule:{item}.active"), false()),
            )
        case "source":
            return _context(event, {"source": {"key": value}})
        case "year":
            key, _, year = value.partition("/")

            if year != "other" and not year.isdecimal():
                raise _unknown()

            number = None if year == "other" else int(year)

            return _context(event, {"source": {"key": key}, "year": {"year": number}})
        case "folder":
            return _folder(event, *value.partition("/")[::2])
        case _:
            raise _unknown()


def _game(event: type[ActivityEvent], game_id: UUID) -> ColumnElement[bool]:
    item = str(game_id)
    # As text, to compare with the id that is stored in the context.
    recordings_now = select(cast(Recording.id, Text)).where(Recording.game_id == game_id)

    return or_(
        _target(event, "game", item),
        _context(event, {"game": {"id": item}}),
        _context(event, {"earlier_games": [{"id": item}]}),
        event.context[("recording", "id")].astext.in_(recordings_now),
    )


def _file(event: type[ActivityEvent], entry_id: UUID) -> ColumnElement[bool]:
    item = str(entry_id)
    recordings = (
        select(cast(Rendition.recording_id, Text))
        .join(Entry, Entry.content_id == Rendition.content_id)
        .where(Entry.id == entry_id)
    )
    found_by = select(Entry.first_seen_event_id).where(Entry.id == entry_id)

    return or_(
        _target(event, "entry", item),
        _context(event, {"file": {"id": item}}),
        event.context[("recording", "id")].astext.in_(recordings),
        event.id.in_(found_by),
    )


def _folder(event: type[ActivityEvent], source_key: str, path: str) -> ColumnElement[bool]:
    """The folder itself and what checks found in it."""
    found_in_it = (
        select(Entry.first_seen_event_id)
        .join(Source, Source.id == Entry.source_id)
        .where(Source.key == source_key, Entry.relative_path.startswith(f"{path}/", autoescape=True))
    )

    return or_(
        _context(event, {"source": {"key": source_key}, "folder": {"path": path}}),
        event.id.in_(found_in_it),
    )


def _target(event: type[ActivityEvent], target_type: str, target_id: str) -> ColumnElement[bool]:
    return and_(event.target_type == target_type, func.coalesce(event.target_id == target_id, false()))


def _context(event: type[ActivityEvent], part: dict[str, Any]) -> ColumnElement[bool]:
    return func.coalesce(event.context.contains(part), false())


def _id(value: str) -> UUID:
    try:
        return UUID(value)
    except ValueError as error:
        raise _unknown() from error


def _unknown() -> InvalidRequest:
    return InvalidRequest("This link does not lead to anything here.", code="unknown_about")
