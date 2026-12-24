"""How the library writes to the activity history."""

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent
from runback.activity.service import OWNER, record
from runback.activity.undo import UNDO_KEY_PREFIX
from runback.core.db import Json

# before, after
type Change = tuple[Any, Any]


def record_change(
    db: Session,
    action: str,
    *,
    target_type: str,
    target_id: UUID,
    target_label: str | None,
    summary: str,
    changes: Mapping[str, Any] | None = None,
    parent_event_id: UUID | None = None,
    corrects_event_id: UUID | None = None,
    facts: Mapping[str, Any] | None = None,
) -> ActivityEvent:
    """`corrects_event_id` is set when this change undoes an earlier one.

    A `Change` in `changes` is stored in the before and after form that the whole history uses, so a
    text that history could not keep exactly is marked there.
    """
    return record(
        db,
        actor=OWNER,
        action=action,
        target_type=target_type,
        target_id=target_id,
        target_label=target_label,
        summary=f"Undone: {summary}" if corrects_event_id else summary,
        changes=None if changes is None else _stored(changes),
        source="web",
        # The key by which the history knows that a change was undone.
        idempotency_key=f"{UNDO_KEY_PREFIX}{corrects_event_id}" if corrects_event_id else None,
        parent_event_id=parent_event_id,
        corrects_event_id=corrects_event_id,
        facts=facts,
    )


def _stored(changes: Mapping[str, Any]) -> Json:
    return {
        name: {"before": value[0], "after": value[1]} if isinstance(value, tuple) else value
        for name, value in changes.items()
    }


def changed_fields(row: Any, values: Mapping[str, Any]) -> dict[str, Change]:
    return {
        name: (getattr(row, name), value) for name, value in values.items() if getattr(row, name) != value
    }


def clock_text(position_ms: int) -> str:
    """1:02:03, or 2:03 below an hour."""
    minutes, seconds = divmod(position_ms // 1000, 60)
    hours, minutes = divmod(minutes, 60)

    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"
