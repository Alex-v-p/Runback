"""Turning events into the lines that the history API returns: words, labels, links and the undo."""

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from runback.activity import history, undo
from runback.activity.models import ActivityEvent
from runback.activity.schemas import ActivityEventOut, ActivityLink
from runback.activity.service import OWNER
from runback.activity.words import Words, describe, is_undo, kind_of

# Undo chains are followed to the first change; this bounds a broken link.
MAX_UNDO_CHAIN = 100


def present(
    db: Session, events: Sequence[ActivityEvent], *, search: Sequence[str] = ()
) -> list[ActivityEventOut]:
    ids = [event.id for event in events]
    parts = history.parts_of(db, ids)
    corrections = history.corrections_of(db, ids)
    answers = history.answers_of(db, ids)

    return [
        _line(
            db,
            event,
            parts.get(event.id, []),
            corrections.get(event.id, []),
            answers.get(event.id, []),
            search,
        )
        for event in events
    ]


def _line(
    db: Session,
    event: ActivityEvent,
    parts: list[ActivityEvent],
    corrections: list[ActivityEvent],
    answers: list[ActivityEvent],
    search: Sequence[str],
) -> ActivityEventOut:
    words = _words(db, event, parts)
    undone = next((item for item in corrections if is_undo(item)), None)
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
            "part_count": len(parts),
            "has_failed_parts": any(part.outcome == "failed" for part in parts),
            "corrected_by_ids": [item.id for item in corrections],
            "undone_by": _link(undone),
            "answered_by": _link(answer),
            "can_undo": _can_undo(db, event, undone),
            "found": _found(event, parts, words, search),
            "recordings_not_back": undo.recordings_not_back(event),
        }
    )


def reference_of(correlation_id: UUID | None) -> str | None:
    """The last 8 characters, which are the random ones, in two groups of four (rule 396)."""
    if correlation_id is None:
        return None

    digits = correlation_id.hex[-8:]

    return f"{digits[:4]}-{digits[4:]}"


def _words(db: Session, event: ActivityEvent, parts: list[ActivityEvent]) -> Words:
    if not is_undo(event):
        return describe(event, parts)

    first = event
    depth = 0

    while first.corrects_event_id is not None and is_undo(first) and depth < MAX_UNDO_CHAIN:
        earlier = db.get(ActivityEvent, first.corrects_event_id)

        if earlier is None:
            break

        first = earlier
        depth += 1

    if depth == 0:
        return describe(event, parts)

    first_parts = history.parts_of(db, [first.id]).get(first.id, [])

    return describe(event, parts, describe(first, first_parts), depth)


def _link(event: ActivityEvent | None) -> ActivityLink | None:
    return None if event is None else ActivityLink(id=event.id, occurred_at=event.occurred_at)


def _can_undo(db: Session, event: ActivityEvent, undone: ActivityEvent | None) -> bool:
    """The same check as the undo itself, so that no line offers what would be refused."""
    if undone is not None:
        return False

    return undo.plan(db, event, OWNER).available


def _found(
    event: ActivityEvent, parts: Sequence[ActivityEvent], words: Words, search: Sequence[str]
) -> str | None:
    """Where a search word stands that the two lines of the entry don't show (rule of Y7)."""
    shown = f"{words.title} {words.detail or ''}".casefold()
    hidden = [word.casefold() for word in search if word.casefold() not in shown]

    if not hidden:
        return None

    word = hidden[0]

    for text in _texts(event.changes):
        if word in text.casefold():
            return _piece(text, word)

    names = [
        part.target_label for part in parts if part.target_label and word in part.target_label.casefold()
    ]

    if names:
        more = f" and {len(names) - 1} more that fit" if len(names) > 1 else ""

        return f"With {names[0]}{more}."

    for text in _texts(event.context) + _texts(event.facts):
        if word in text.casefold():
            return text

    reference = reference_of(event.correlation_id)

    if reference and word.replace("-", "") in reference.replace("-", ""):
        return f"Reference {reference}."

    return None


def _texts(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]

    if isinstance(value, dict):
        return [text for name, item in value.items() if name != "id" for text in _texts(item)]

    if isinstance(value, list):
        return [text for item in value for text in _texts(item)]

    return []


def _piece(text: str, word: str, around: int = 30) -> str:
    start = max(text.casefold().find(word) - around, 0)
    end = start + len(word) + 2 * around
    before = "… " if start > 0 else ""
    after = " …" if end < len(text) else ""

    return f"“{before}{text[start:end].strip()}{after}”"
