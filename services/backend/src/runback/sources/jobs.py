"""The background work of this package, and what the app starts by itself."""

from collections.abc import Mapping
from datetime import timedelta
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from runback.core import clock
from runback.core.db import Json
from runback.jobs.contracts import JobContext, JobHandler, PeriodicJob
from runback.sources.comparison import COMPARE_KIND, CompareRequest, run_comparison
from runback.sources.models import Dataset, Source
from runback.sources.scan import run_scan
from runback.sources.scan_requests import SCAN_KIND, ScanRequest, request_scan
from runback.sources.service import file_source
from runback.sources.settings import rescan_interval

REACHABILITY_KIND = "sources.check_reachability"
REACHABILITY_INTERVAL = timedelta(minutes=15)

OUT_OF_REACH = ("offline", "denied")


class ReachabilityRequest(BaseModel):
    """Everything: looking at the top folders takes no time."""


def check_reachability(context: JobContext, _request: ReachabilityRequest) -> Json:
    """Scans a folder soon after it went away or came back, without waiting for the regular scan."""
    with context.db() as db:
        rows = db.execute(
            select(Source, Dataset)
            .outerjoin(Dataset, Dataset.source_id == Source.id)
            .where(
                Source.removed_at.is_(None),
                Source.enabled,
                # A source that was away at its first scan has no datasets yet.
                func.coalesce(Dataset.health, Source.health) != "unknown",
            )
            .order_by(Source.id, Dataset.id)
        ).all()

    changed: list[UUID] = []
    changed_sources: list[UUID] = []

    for source, dataset in rows:
        context.check_stop()

        if dataset is None:
            is_away = file_source(source).check("").state in OUT_OF_REACH

            if is_away != (source.health in OUT_OF_REACH):
                changed_sources.append(source.id)

            continue

        is_away = file_source(source).check(dataset.relative_path).state in OUT_OF_REACH

        if is_away != (dataset.health in OUT_OF_REACH):
            changed.append(dataset.id)

    if changed:
        with context.db() as db:
            request_scan(db, ScanRequest(dataset_ids=sorted(changed)), trigger="returned")

    for source_id in changed_sources:
        with context.db() as db:
            request_scan(db, ScanRequest(source_ids=[source_id]), trigger="returned")

    return {"changed": len(changed) + len(changed_sources)}


def _reachability_interval(db: Session) -> timedelta | None:
    """Off together with the regular scans: then only the owner starts one."""
    interval = rescan_interval(db)

    return None if interval is None else min(interval, REACHABILITY_INTERVAL)


def _whole_library(db: Session) -> Mapping[str, BaseModel]:
    """One scan for all sources: a file that moved between two of them is only recognised together.

    Adding a source starts a scan of its own. Until one source is older than the interval, a regular
    scan would only read a new library for the second time.
    """
    interval = rescan_interval(db)

    if interval is None:
        return {}

    is_due = exists().where(
        Source.removed_at.is_(None), Source.enabled, Source.created_at <= clock.now() - interval
    )

    return {"library": ScanRequest()} if db.scalar(select(is_due)) else {}


def _all_folders(_db: Session) -> Mapping[str, BaseModel]:
    return {"library": ReachabilityRequest()}


HANDLERS: list[JobHandler] = [
    JobHandler(
        kind=SCAN_KIND,
        payload=ScanRequest,
        resource="scan",
        run=run_scan,
        # One scan at a time, whatever it was asked about: a key per dataset could not cover a scan of
        # several, and files move between datasets. A later one waits in the queue, not in a worker.
        exclusive=lambda _request: SCAN_KIND,
    ),
    JobHandler(kind=COMPARE_KIND, payload=CompareRequest, resource="media", run=run_comparison),
    JobHandler(kind=REACHABILITY_KIND, payload=ReachabilityRequest, resource="scan", run=check_reachability),
]

PERIODIC: list[PeriodicJob] = [
    PeriodicJob(kind=SCAN_KIND, interval=rescan_interval, payloads=_whole_library),
    PeriodicJob(kind=REACHABILITY_KIND, interval=_reachability_interval, payloads=_all_folders),
]
