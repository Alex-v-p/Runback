"""Turning events into the lines that the history API returns: words, labels, links and the undo."""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.activity import history, search, undo
from runback.activity.models import ActivityEvent
from runback.activity.schemas import ActivityEventOut, ActivityLink
from runback.activity.undoable import undoable_ids
from runback.activity.words import NO_PARTS, Parts, Words, describe, is_undo, kind_of

# Undo chains are followed to the first change; this bounds a broken link.
MAX_UNDO_CHAIN = 100


def present(
    db: Session, events: Sequence[ActivityEvent], *, words: Sequence[str] = ()
) -> list[ActivityEventOut]:
    """All lines together, in a number of queries that doesn't grow with them. `words`: those searched for."""
    ids = [event.id for event in events]
    first_changes = _first_changes(db, events)
    parts = history.parts_of(db, [*events, *(first for first, _ in first_changes.values())])
    corrections = history.corrections_of(db, ids)
    answers = history.answers_of(db, ids)
    undone_by = {
        event_id: next((item for item in found if is_undo(item)), None)
        for event_id, found in corrections.items()
    }
    can_undo = undoable_ids(db, [event for event in events if undone_by.get(event.id) is None])
    said = {event.id: _words(event, parts, first_changes.get(event.id)) for event in events}
    found = _found(db, events, said, words) if words else {}

    return [
        _line(
            event,
            said[event.id],
            parts.get(event.id, NO_PARTS),
            corrections.get(event.id, []),
            undone_by.get(event.id),
            answers.get(event.id, []),
            can_undo=event.id in can_undo,
            found=found.get(event.id),
        )
        for event in events
    ]


def _line(
    event: ActivityEvent,
    words: Words,
    parts: Parts,
    corrections: Sequence[ActivityEvent],
    undone_by: ActivityEvent | None,
    answers: Sequence[ActivityEvent],
    *,
    can_undo: bool,
    found: str | None,
) -> ActivityEventOut:
    answer = answers[-1] if answers else None
    # Asked work shows how it ended on its own line.
    outcome = answer.outcome if answer and event.action in history.ASKED_ACTIONS else event.outcome
    stored = {
        name: getattr(event, name)
        for name in ActivityEventOut.model_fields
        if hasattr(event, name) and name not in ("outcome",)
    }

    return ActivityEventOut.model_validate(
        {
            **stored,
            "outcome": outcome,
            "title": words.title,
            "detail": words.detail,
            "history_title": words.history or words.title,
            "kind": kind_of(event.action),
            "marks": event.marks or [],
            "reference": reference_of(event.correlation_id),
            "part_count": parts.count,
            "has_failed_parts": parts.has_failed,
            "corrected_by_ids": [item.id for item in corrections],
            "undone_by": _link(undone_by),
            "answered_by": _link(answer),
            "can_undo": can_undo,
            "found": found,
            "recordings_not_back": undo.recordings_not_back(event),
        }
    )


def reference_of(correlation_id: UUID | None) -> str | None:
    """The last 8 characters, which are the random ones, in two groups of four (rule 396)."""
    if correlation_id is None:
        return None

    digits = correlation_id.hex[-8:]

    return f"{digits[:4]}-{digits[4:]}"


def _words(
    event: ActivityEvent, parts: dict[UUID, Parts], first_change: tuple[ActivityEvent, int] | None
) -> Words:
    own_parts = parts.get(event.id, NO_PARTS)

    if first_change is None:
        return describe(event, own_parts)

    first, depth = first_change

    return describe(event, own_parts, describe(first, parts.get(first.id, NO_PARTS)), depth)


def _first_changes(db: Session, events: Sequence[ActivityEvent]) -> dict[UUID, tuple[ActivityEvent, int]]:
    """For each undo: the change at the start of its chain, and how many undos lie in between."""
    # How far each chain was followed. All of them take a step at the same time.
    reached = {event.id: (event, 0) for event in events if is_undo(event)}
    known = {event.id: event for event in events}

    for _ in range(MAX_UNDO_CHAIN):
        next_ids = {
            event_id: event.corrects_event_id
            for event_id, (event, _) in reached.items()
            if event.corrects_event_id is not None and is_undo(event)
        }
        missing = {item for item in next_ids.values() if item not in known}

        if missing:
            query = select(ActivityEvent).where(ActivityEvent.id.in_(missing))
            known |= {event.id: event for event in db.scalars(query)}

        steps = {
            event_id: (known[next_id], reached[event_id][1] + 1)
            for event_id, next_id in next_ids.items()
            if next_id in known
        }

        if not steps:
            break

        reached |= steps

    return {event_id: found for event_id, found in reached.items() if found[1] > 0}


def _link(event: ActivityEvent | None) -> ActivityLink | None:
    return None if event is None else ActivityLink(id=event.id, occurred_at=event.occurred_at)


def _found(
    db: Session, events: Sequence[ActivityEvent], said: dict[UUID, Words], words: Sequence[str]
) -> dict[UUID, str | None]:
    """Per line: where the first search word stands that its two lines don't show."""
    hidden = {
        event.id: word
        for event in events
        if (word := search.first_hidden_word(f"{said[event.id].title} {said[event.id].detail or ''}", words))
    }
    in_parts = {
        word: search.parts_with_word(db, [item for item, wanted in hidden.items() if wanted == word], word)
        for word in set(hidden.values())
    }

    return {
        event.id: search.place_of(
            event, word, reference_of(event.correlation_id), in_parts[word].get(event.id)
        )
        for event in events
        if (word := hidden.get(event.id))
    }
