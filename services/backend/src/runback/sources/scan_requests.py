"""Asking for a scan. The scan itself is in `scan.py`."""

from datetime import datetime
from typing import Literal, get_args
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy.orm import Session

from runback.activity.service import OWNER, Actor, record
from runback.jobs.models import Job
from runback.jobs.service import enqueue

SCAN_KIND = "sources.scan"


# Before the work on single files: what is there comes first.
SCAN_PRIORITY = 20


# Why the app started a scan by itself.
AppTrigger = Literal["schedule", "added", "growing", "returned"]


ScanTrigger = AppTrigger | Literal["owner", "confirmed"]


class ScanRequest(BaseModel):
    """Everything when both lists are empty. Naming a source includes year folders that are new in it.

    Why it was asked for is not in here: a later scan settles the failure of an earlier one only when
    their payloads are equal.
    """

    source_ids: list[UUID] = []
    dataset_ids: list[UUID] = []
    # The question the owner answered with "yes, these files are really gone".
    confirmed_run_id: UUID | None = None


def request_scan(
    db: Session,
    request: ScanRequest,
    *,
    trigger: AppTrigger = "schedule",
    by_owner: bool = False,
    run_after: datetime | None = None,
    slot: str = "",
) -> Job:
    """Call it last in a transaction: it locks a job that already waits.

    `trigger` says why the app asks. It means nothing when the owner does.
    """
    scope = sorted(str(scope_id) for scope_id in (*request.source_ids, *request.dataset_ids))
    parts = [",".join(scope) or "everything", str(request.confirmed_run_id or ""), slot]
    is_one_source = len(request.source_ids) == 1

    return enqueue(
        db,
        SCAN_KIND,
        request,
        dedupe_key="|".join(parts),
        priority=SCAN_PRIORITY,
        requested_by=OWNER if by_owner else Actor("app", trigger),
        run_after=run_after,
        source_id=request.source_ids[0] if is_one_source else None,
        target_type="source" if is_one_source else "library",
        target_id=str(request.source_ids[0]) if is_one_source else None,
    )


def trigger_of(job: Job, request: ScanRequest) -> ScanTrigger:
    if request.confirmed_run_id is not None:
        return "confirmed"

    actor_type, _, label = job.requested_by.partition(":")

    if actor_type == "owner":
        return "owner"

    # The regular scans are started by the job queue, which gives no reason.
    return next((trigger for trigger in get_args(AppTrigger) if trigger == label), "schedule")


def request_scan_as_owner(db: Session, request: ScanRequest, label: str) -> Job:
    job = request_scan(db, request, by_owner=True)
    record(
        db,
        actor=OWNER,
        action="scan.requested",
        target_type=job.target_type or "library",
        target_id=job.target_id,
        target_label=label,
        outcome="pending",
        summary=f"Asked for a scan of {label}",
        source="sources",
        correlation_id=job.correlation_id,
        # A second click while the scan waits is the same request.
        idempotency_key=f"scan.requested:{job.id}",
    )

    return job
