"""Starts the periodic jobs of all features, once per target and time slot."""

import logging
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from runback.activity.service import APP
from runback.core.db import session_scope
from runback.core.ids import new_id
from runback.jobs.contracts import PeriodicJob
from runback.jobs.models import Job, PeriodicSlot
from runback.jobs.service import enqueue

logger = logging.getLogger(__name__)

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def enqueue_periodic_jobs() -> None:
    """Every worker calls this often; the slots in the database decide which one starts a job."""
    # Imported here: features.py imports this package.
    from runback.features import PERIODIC_JOBS

    for periodic in PERIODIC_JOBS:
        try:
            with session_scope() as session:
                _enqueue_due(session, periodic)
        except Exception:
            # One feature's mistake must not stop the regular work of the others.
            logger.exception("Could not start the periodic job %s", periodic.kind)


def _enqueue_due(db: Session, periodic: PeriodicJob) -> None:
    interval = periodic.interval(db)

    if interval is None or interval <= timedelta(0):
        return

    now = db.scalars(select(func.clock_timestamp())).one()
    slot_start = _slot_start(now, interval)

    # Sorted: two workers that lock the same slots in another order would block each other.
    for key, payload in sorted(periodic.payloads(db).items(), key=lambda item: item[0]):
        if not _take_slot(db, periodic.kind, key, slot_start):
            continue

        # Without this, every slot that passes during one long run would leave another job behind it.
        if _is_already_waiting(db, periodic.kind, payload):
            continue

        enqueue(
            db,
            periodic.kind,
            payload,
            dedupe_key=f"{key}@{slot_start.isoformat()}",
            exclusive_target=key,
            correlation_id=new_id(),
            requested_by=APP,
            source_id=periodic.source_of(db, key) if periodic.source_of else None,
            target_type=periodic.target_type,
            target_id=key if periodic.target_type else None,
        )


def _slot_start(now: datetime, interval: timedelta) -> datetime:
    return EPOCH + ((now - EPOCH) // interval) * interval


def _take_slot(db: Session, kind: str, key: str, slot_start: datetime) -> bool:
    """True for the first caller in this slot. A second worker waits here until the first commits."""
    statement = insert(PeriodicSlot).values(kind=kind, target_key=key, slot_start=slot_start)
    taken = db.scalar(
        statement.on_conflict_do_update(
            index_elements=[PeriodicSlot.kind, PeriodicSlot.target_key],
            set_={"slot_start": statement.excluded.slot_start},
            where=PeriodicSlot.slot_start < statement.excluded.slot_start,
        ).returning(PeriodicSlot.slot_start)
    )

    return taken is not None


def _is_already_waiting(db: Session, kind: str, payload: BaseModel) -> bool:
    """Whether this exact work is queued and has not started yet, so it will see today's files.

    A failed run that waits for another try does not count: it must not hold up the next slot.
    """
    waiting = db.scalar(
        select(Job.id)
        .where(
            Job.kind == kind,
            Job.state == "queued",
            # Or it looked already and waits for its source.
            or_(Job.attempts == 0, Job.waiting_reason.is_not(None)),
            Job.payload == payload.model_dump(mode="json"),
        )
        .limit(1)
    )

    return waiting is not None
