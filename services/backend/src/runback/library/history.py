"""How the library writes to the activity history."""

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent
from runback.activity.service import OWNER, record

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
) -> ActivityEvent:
    """`corrects_event_id` is set when this change undoes an earlier one."""
    return record(
        db,
        actor=OWNER,
        action=action,
        target_type=target_type,
        target_id=target_id,
        target_label=target_label,
        summary=f"Undone: {summary}" if corrects_event_id else summary,
        changes=changes,
        source="web",
        parent_event_id=parent_event_id,
        corrects_event_id=corrects_event_id,
    )


def changed_fields(row: Any, values: Mapping[str, Any]) -> dict[str, Change]:
    return {
        name: (getattr(row, name), value) for name, value in values.items() if getattr(row, name) != value
    }


def clock_text(position_ms: int) -> str:
    """1:02:03, or 2:03 below an hour."""
    minutes, seconds = divmod(position_ms // 1000, 60)
    hours, minutes = divmod(minutes, 60)

    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"
