"""The history entry about how work ended, written in the transaction that ends the job.

Work the owner asked for with a history entry (`job.asked_event_id`) gets every ending, and its entry
answers that one. Other work gets an entry when it fails or is cancelled. Work that the app does by
itself and that keeps failing has one entry until it works again, which gets an entry too.
"""

import hashlib
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent, Outcome
from runback.activity.service import APP, OWNER, Actor, record
from runback.core.browser import Browser
from runback.jobs.models import Job, JobAttempt, JobState

WORK_FINISHED = "work.finished"
WORK_FAILED = "work.failed"
WORK_CANCELLED = "work.cancelled"
WORK_RETRIED = "work.retried"
WORK_ACTIONS = (WORK_FINISHED, WORK_FAILED, WORK_CANCELLED, WORK_RETRIED)

SOURCE = "jobs"

# Ids from the payload that name what was made. A preview is only ever told apart by its asset: two
# of one video, height and sound track can stand side by side.
MADE_ID_KEYS = ("asset_id", "frame_id")

# Handlers that write the entry about a stop themselves, with what they know about it. By job kind.
OWN_STOP_ENTRIES = {"sources.scan": "scan.stopped"}


def record_end(db: Session, job: Job, *, after_attempt: bool) -> None:
    """Call it once, when `job` has become succeeded, failed or cancelled.

    `after_attempt`: a worker ran it until now, so its handler may have written about the stop.
    """
    if job.state == "cancelled" and after_attempt and _handler_wrote_the_stop(db, job):
        return

    asked = _asked_event(db, job)

    if asked is not None:
        _record(db, job, job.state, answers=asked)
        return

    latest = _latest_entry(db, job)
    has_open_failure = latest is not None and latest.action == WORK_FAILED

    if job.state == "succeeded":
        if has_open_failure:
            _record(db, job, job.state, answers=latest)
    elif job.state == "failed" and has_open_failure and not _is_asked_by_owner(job):
        # Regular work that keeps failing would fill the history with the same line.
        return
    else:
        _record(db, job, job.state)


def record_retry(db: Session, job: Job) -> None:
    """The owner started work again that an entry of theirs asked for: it is busy once more."""
    asked = _asked_event(db, job)

    if asked is None:
        return

    record(
        db,
        actor=OWNER,
        action=WORK_RETRIED,
        outcome="pending",
        summary="Tried the work again",
        answers_event_id=asked.id,
        **_about(job, asked),
    )


def _record(db: Session, job: Job, state: JobState, *, answers: ActivityEvent | None = None) -> None:
    about = _about(job, answers)
    action: str
    outcome: Outcome
    actor: Actor = APP
    browser: Browser | None = None

    if state == "succeeded":
        action, outcome, summary = WORK_FINISHED, "succeeded", "The work is done"
    elif state == "failed":
        action, outcome, summary = WORK_FAILED, "failed", "The work failed"
        about["facts"]["error_code"] = job.error_code
    else:
        # Only the owner can cancel work.
        action, outcome, summary = WORK_CANCELLED, "cancelled", "Stopped the work"
        actor = OWNER

        if job.device_label:
            browser = Browser(job.device_label, job.auth_session_id)

    record(
        db,
        actor=actor,
        action=action,
        outcome=outcome,
        summary=summary,
        browser=browser,
        answers_event_id=None if answers is None else answers.id,
        **about,
    )


def _about(job: Job, earlier: ActivityEvent | None) -> dict[str, Any]:
    """The target of the entry that is answered, so that both are found in the same history."""
    if earlier is not None:
        target_type = earlier.target_type
        target_id = earlier.target_id
        target_label = earlier.target_label
    else:
        target_type, target_id = _target(job)
        target_label = None

    return {
        "target_type": target_type,
        "target_id": target_id,
        "target_label": target_label,
        "facts": _facts(job),
        "source": SOURCE,
        "correlation_id": job.correlation_id,
    }


def _facts(job: Job) -> dict[str, Any]:
    made = {key: job.payload[key] for key in MADE_ID_KEYS if key in job.payload}

    return {"work": job.kind, "work_key": _work_key(job), "job_id": str(job.id), **made}


def _target(job: Job) -> tuple[str, str]:
    if job.target_type is None or job.target_id is None:
        return "work", job.kind

    return job.target_type, job.target_id


def _work_key(job: Job) -> str:
    """The same for every job that does the same work, whatever its dedupe key."""
    work = json.dumps([job.kind, job.payload], sort_keys=True)

    return hashlib.sha256(work.encode("utf-8")).hexdigest()[:32]


def _latest_entry(db: Session, job: Job) -> ActivityEvent | None:
    target_type, target_id = _target(job)

    return db.scalars(
        select(ActivityEvent)
        .where(
            ActivityEvent.target_type == target_type,
            ActivityEvent.target_id == target_id,
            ActivityEvent.action.in_(WORK_ACTIONS),
            ActivityEvent.facts["work_key"].astext == _work_key(job),
        )
        .order_by(ActivityEvent.occurred_at.desc(), ActivityEvent.id.desc())
        .limit(1)
    ).one_or_none()


def _asked_event(db: Session, job: Job) -> ActivityEvent | None:
    return None if job.asked_event_id is None else db.get(ActivityEvent, job.asked_event_id)


def _is_asked_by_owner(job: Job) -> bool:
    return job.requested_by.partition(":")[0] == OWNER.type


def _handler_wrote_the_stop(db: Session, job: Job) -> bool:
    action = OWN_STOP_ENTRIES.get(job.kind)

    # Not `job.started_at`: the same scan may have been stopped before, and started again.
    started_at = db.scalar(
        select(JobAttempt.started_at).where(JobAttempt.job_id == job.id, JobAttempt.number == job.attempts)
    )

    if action is None or started_at is None:
        return False

    written = select(ActivityEvent.id).where(
        ActivityEvent.action == action,
        # Also equal when neither has one.
        ActivityEvent.correlation_id.is_not_distinct_from(job.correlation_id),
        ActivityEvent.occurred_at >= started_at,
    )

    return db.scalar(written.limit(1)) is not None
