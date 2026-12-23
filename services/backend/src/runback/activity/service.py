"""Recording what changed, when, and whether it was the owner, the app, a connector or AI."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from pydantic_core import to_jsonable_python
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent, Outcome
from runback.core.correlation import current_correlation_id
from runback.core.db import Json
from runback.core.enums import ActorType

# Compared with the letters of a key only, so `api_key`, `apiKey` and `API-Key` all match.
SENSITIVE_KEY_PARTS = ("password", "token", "cookie", "authorization", "prompt", "secret", "apikey")


@dataclass(frozen=True)
class Actor:
    type: ActorType
    label: str | None = None


OWNER = Actor("owner")
APP = Actor("app")


class SensitiveActivityData(ValueError):
    """A programming error: history must never hold credentials or raw prompts."""


def record(
    db: Session,
    *,
    actor: Actor,
    action: str,
    target_type: str,
    target_id: str | UUID | None = None,
    target_label: str | None = None,
    outcome: Outcome = "succeeded",
    summary: str,
    changes: Mapping[str, Any] | None = None,
    source: str,
    correlation_id: UUID | None = None,
    idempotency_key: str | None = None,
    parent_event_id: UUID | None = None,
    corrects_event_id: UUID | None = None,
    ai: Mapping[str, Any] | None = None,
) -> ActivityEvent:
    """Appends an event in the caller's transaction, so it exists exactly when the change does.

    A repeated `idempotency_key` adds nothing and returns the first event. Without a
    `correlation_id`, the one of the current request or job is used.
    """
    statement = (
        insert(ActivityEvent)
        .values(
            actor_type=actor.type,
            actor_label=actor.label,
            action=action,
            target_type=target_type,
            target_id=None if target_id is None else str(target_id),
            target_label=target_label,
            outcome=outcome,
            summary=summary,
            changes=_safe_json("changes", changes),
            source=source,
            correlation_id=correlation_id or current_correlation_id(),
            idempotency_key=idempotency_key,
            parent_event_id=parent_event_id,
            corrects_event_id=corrects_event_id,
            ai=_safe_json("ai", ai),
        )
        .on_conflict_do_nothing(index_elements=[ActivityEvent.idempotency_key])
        .returning(ActivityEvent)
    )
    event = db.scalars(statement).one_or_none()

    if event is not None:
        return event

    return db.scalars(select(ActivityEvent).where(ActivityEvent.idempotency_key == idempotency_key)).one()


def _safe_json(field: str, value: Mapping[str, Any] | None) -> Json | None:
    if value is None:
        return None

    # Turns UUIDs, dates and models into JSON first, so nested models are checked as well.
    data: Json = to_jsonable_python(dict(value))
    _reject_sensitive_keys(field, data)

    return data


def _reject_sensitive_keys(path: str, value: Any) -> None:
    if isinstance(value, dict):
        for key, nested in value.items():
            letters = "".join(character for character in key.casefold() if character.isalpha())

            if any(part in letters for part in SENSITIVE_KEY_PARTS):
                raise SensitiveActivityData(f"{path}.{key} looks like a credential or a raw prompt")

            _reject_sensitive_keys(f"{path}.{key}", nested)
    elif isinstance(value, list):
        for nested in value:
            _reject_sensitive_keys(path, nested)
