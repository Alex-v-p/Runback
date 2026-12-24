"""The lines about one thing: `about=game:<id>`, `file:`, `playthrough:`, `search:`, `rule:`,
`source:<key>`, `year:<key>/<year>` and `folder:<key>/<path>` (rule 89).

A line counts when the thing was part of it then (`context`), or belongs to it now.
"""

from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, Text, and_, cast, func, literal_column, not_, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import aliased

from runback.activity.models import ActivityEvent
from runback.activity.words import actions_of
from runback.core.errors import InvalidRequest
from runback.games.models import Recording, Rendition
from runback.sources.models import ContentMatch, Entry, EntryContent, Source

type Event = type[ActivityEvent]


def conditions(event: Event, about: str) -> list[ColumnElement[bool]]:
    """One of these is enough. Apart, because each has an index of its own."""
    kind, _, value = about.partition(":")

    match kind:
        case "game":
            return _game(event, _id(value))
        case "file":
            return _file(event, _id(value))
        case "playthrough":
            item = str(_id(value))

            return [
                _target(event, "playthrough", item),
                event.context.contains({"playthrough": {"id": item}}),
                # Recordings put in, taken out or moved name it among their names of then.
                _names(event).has_key(f"playthrough:{item}"),
            ]
        case "search":
            return [_target(event, "saved_search", str(_id(value)))]
        case "rule":
            item = str(_id(value))

            return [_target(event, "game_rule", item), event.changes.has_key(f"game_rule:{item}.active")]
        case "source":
            return [event.context.contains({"source": {"key": value}})]
        case "year":
            key, _, year = value.partition("/")

            if year != "other" and not year.isdecimal():
                raise _unknown()

            number = None if year == "other" else int(year)

            return [event.context.contains({"source": {"key": key}, "year": {"year": number}})]
        case "folder":
            return _folder(event, *value.partition("/")[::2])
        case _:
            raise _unknown()


def _game(event: Event, game_id: UUID) -> list[ColumnElement[bool]]:
    item = str(game_id)
    # As text, to compare with the id that is stored in the context.
    recordings_now = select(cast(Recording.id, Text)).where(Recording.game_id == game_id)

    return [
        _target(event, "game", item),
        event.context.contains({"game": {"id": item}}),
        event.context.contains({"earlier_games": [{"id": item}]}),
        _recording_id(event).in_(recordings_now),
    ]


def _file(event: Event, entry_id: UUID) -> list[ColumnElement[bool]]:
    item = str(entry_id)
    recordings = (
        select(cast(Rendition.recording_id, Text))
        .join(Entry, Entry.content_id == Rendition.content_id)
        .where(Entry.id == entry_id)
    )
    found_by = select(Entry.first_seen_event_id).where(Entry.id == entry_id)

    return [
        _target(event, "entry", item),
        event.context.contains({"file": {"id": item}}),
        _recording_id(event).in_(recordings),
        event.id.in_(found_by),
        event.id.in_(_decisions_about_moves(entry_id)),
        event.id.in_(_decisions_about_pairs(entry_id)),
    ]


def _decisions_about_moves(entry_id: UUID) -> Any:
    """An answer about several moves has no single target: it only lists the questions."""
    decision = aliased(ActivityEvent)
    question = func.jsonb_build_object("match_ids", func.jsonb_build_array(cast(ContentMatch.id, Text)))

    return select(decision.id).join(
        ContentMatch,
        and_(
            or_(ContentMatch.entry_id == entry_id, ContentMatch.other_entry_id == entry_id),
            decision.changes.contains(cast(question, JSONB)),
        ),
    )


def _decisions_about_pairs(entry_id: UUID) -> Any:
    """The target of such a decision is the copy. The original only stands in the facts."""
    decision = aliased(ActivityEvent)
    pair = func.jsonb_build_object(
        "original", func.jsonb_build_object("content_id", cast(EntryContent.content_id, Text))
    )

    return select(decision.id).join(
        EntryContent, and_(EntryContent.entry_id == entry_id, decision.facts.contains(cast(pair, JSONB)))
    )


def _folder(event: Event, source_key: str, path: str) -> list[ColumnElement[bool]]:
    """The folder itself and what checks found in it."""
    found_in_it = (
        select(Entry.first_seen_event_id)
        .join(Source, Source.id == Entry.source_id)
        .where(
            Source.key == source_key,
            Entry.relative_path.startswith(f"{path}/", autoescape=True),
            Entry.first_seen_event_id.is_not(None),
        )
    )

    return [
        and_(
            event.context.contains({"source": {"key": source_key}, "folder": {"path": path}}),
            # A file has its folder in its context. What the owner did with the file is not listed here.
            or_(not_(event.context.has_key("file")), event.action.in_(actions_of("found-files"))),
        ),
        event.id.in_(found_in_it),
    ]


def _names(event: Event) -> Any:
    # Written like the index on it, or the index is not used. The same goes for the next.
    return event.facts.op("->", return_type=JSONB())(literal_column("'names'"))


def _recording_id(event: Event) -> ColumnElement[str]:
    return event.context.op("#>>", return_type=Text())(literal_column("'{recording,id}'"))


def _target(event: Event, target_type: str, target_id: str) -> ColumnElement[bool]:
    return and_(event.target_type == target_type, event.target_id == target_id)


def _id(value: str) -> UUID:
    try:
        return UUID(value)
    except ValueError as error:
        raise _unknown() from error


def _unknown() -> InvalidRequest:
    return InvalidRequest("This link does not lead to anything here.", code="unknown_about")
