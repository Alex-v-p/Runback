"""Recording what changed, when, and whether it was the owner, the app, a connector or AI."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from runback.activity.context import context_of
from runback.activity.models import ActivityEvent, Mark, Outcome
from runback.activity.safety import (
    MAX_SHORT_LABEL_LENGTH,
    MAX_SUMMARY_LENGTH,
    MAX_TARGET_LABEL_LENGTH,
    ActivityDataTooLarge,
    SensitiveActivityData,
    safe_identifier,
    safe_json,
    safe_text,
)
from runback.core.browser import Browser, answers_in_check_up, current_browser
from runback.core.correlation import current_correlation_id
from runback.core.db import Json
from runback.core.enums import ActorType

__all__ = [
    "APP",
    "OWNER",
    "ActivityDataTooLarge",
    "Actor",
    "SensitiveActivityData",
    "find_by_idempotency_key",
    "find_unanswered",
    "record",
]


@dataclass(frozen=True)
class Actor:
    type: ActorType
    label: str | None = None


OWNER = Actor("owner")
APP = Actor("app")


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
    context: Mapping[str, Any] | None = None,
    facts: Mapping[str, Any] | None = None,
    marks: Collection[Mark] = (),
    browser: Browser | None = None,
    answers_event_id: UUID | None = None,
) -> ActivityEvent:
    """Appends an event in the caller's transaction, so it exists exactly when the change does.

    A repeated `idempotency_key` adds nothing and returns the first event, also when both arrive at
    the same moment: the second waits for the first to commit. It cannot stop the caller from applying
    the change twice; `find_by_idempotency_key` tells beforehand. Without a `correlation_id`, the one
    of the parent event, the current request or the job is used.

    Parts of one task point to it with `parent_event_id`. There is one level: a part of a part is
    filed under the task.

    A change that can be undone is written as `changes={"field": {"before": x, "after": y}}`
    (see `activity.undo`). Refer to large things by id: `changes` and `ai` have a size limit.

    `context` says what the event was about, with the names of now; without it the target tells
    (`activity.context`). Record after the change was made. `facts` holds what a sentence about the event
    needs besides `changes`: undo never looks at it. `marks` are second kinds; an answer that the page says
    was given in the check-up gets that one by itself. `answers_event_id` names the question or absence
    that ends here, which is no undo and no correction.

    An event of the owner keeps the browser of the current request. Pass `browser` when there is none yet.

    Text that looks like a password, token or cookie is replaced before it is stored. A field change
    that this altered is marked `not_kept` and cannot be undone. Ids and keys that hold one are refused.
    """
    if idempotency_key is not None:
        safe_identifier("idempotency_key", idempotency_key)

    if parent_event_id is not None:
        parent = db.get(ActivityEvent, parent_event_id)

        if parent is not None:
            parent_event_id = parent.parent_event_id or parent.id
            correlation_id = correlation_id or parent.correlation_id

    if actor.type == "owner":
        browser = browser or current_browser()

    statement = (
        insert(ActivityEvent)
        .values(
            actor_type=actor.type,
            actor_label=None if actor.label is None else safe_text(actor.label, MAX_SHORT_LABEL_LENGTH),
            action=safe_identifier("action", action),
            target_type=target_type,
            target_id=None if target_id is None else safe_identifier("target_id", str(target_id)),
            target_label=None if target_label is None else safe_text(target_label, MAX_TARGET_LABEL_LENGTH),
            outcome=outcome,
            summary=safe_text(summary, MAX_SUMMARY_LENGTH),
            changes=safe_json("changes", changes),
            source=safe_text(source, MAX_SHORT_LABEL_LENGTH),
            correlation_id=correlation_id or current_correlation_id(),
            idempotency_key=idempotency_key,
            parent_event_id=parent_event_id,
            corrects_event_id=corrects_event_id,
            ai=safe_json("ai", ai),
            context=safe_json("context", context or _context(db, target_type, target_id)),
            facts=safe_json("facts", facts),
            marks=_marks(actor, marks),
            device_label=_device_label(browser),
            auth_session_id=None if browser is None else browser.auth_session_id,
            answers_event_id=answers_event_id,
        )
        .on_conflict_do_nothing(index_elements=[ActivityEvent.idempotency_key])
        .returning(ActivityEvent)
    )
    event = db.scalars(statement).one_or_none()

    if event is not None:
        return event

    # Only a key that exists already makes the insert add nothing.
    assert idempotency_key is not None
    first = find_by_idempotency_key(db, idempotency_key)
    assert first is not None

    return first


def find_by_idempotency_key(db: Session, idempotency_key: str) -> ActivityEvent | None:
    return db.scalars(
        select(ActivityEvent).where(ActivityEvent.idempotency_key == idempotency_key)
    ).one_or_none()


def find_unanswered(
    db: Session, target_type: str, target_id: str | UUID, actions: Collection[str]
) -> ActivityEvent | None:
    """The latest event of these kinds about the target, unless a later one answers it already."""
    latest = db.scalars(
        select(ActivityEvent)
        .where(
            ActivityEvent.target_type == target_type,
            ActivityEvent.target_id == str(target_id),
            ActivityEvent.action.in_(actions),
        )
        .order_by(ActivityEvent.occurred_at.desc(), ActivityEvent.id.desc())
        .limit(1)
    ).one_or_none()

    if latest is None:
        return None

    answer = select(ActivityEvent.id).where(ActivityEvent.answers_event_id == latest.id).limit(1)

    return latest if db.scalar(answer) is None else None


def _context(db: Session, target_type: str, target_id: str | UUID | None) -> Json | None:
    return context_of(db, target_type, None if target_id is None else str(target_id))


def _marks(actor: Actor, marks: Collection[Mark]) -> list[Mark] | None:
    found = set(marks)

    if actor.type == "owner" and answers_in_check_up():
        found.add("check-up")

    return sorted(found) or None


def _device_label(browser: Browser | None) -> str | None:
    if browser is None or browser.label is None:
        return None

    return safe_text(browser.label, MAX_SHORT_LABEL_LENGTH)
