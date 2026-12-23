"""The background work of this package, and what the app starts by itself."""

from collections.abc import Mapping
from datetime import timedelta

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.core.db import Json
from runback.jobs.contracts import JobContext, JobHandler, PeriodicJob
from runback.sources.comparison import COMPARE_KIND, CompareRequest, run_comparison
from runback.sources.models import Dataset, Source
from runback.sources.scan import SCAN_KIND, ScanRequest, request_scan, run_scan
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
            .join(Dataset, Dataset.source_id == Source.id)
            .where(Source.removed_at.is_(None), Source.enabled, Dataset.health != "unknown")
            .order_by(Dataset.id)
        ).all()

    changed = []

    for source, dataset in rows:
        context.check_stop()
        is_away = file_source(source).check(dataset.relative_path).state in OUT_OF_REACH

        if is_away != (dataset.health in OUT_OF_REACH):
            changed.append(dataset.id)

    if changed:
        with context.db() as db:
            request_scan(db, ScanRequest(dataset_ids=sorted(changed), trigger="returned"))

    return {"changed": len(changed)}


def _reachability_interval(db: Session) -> timedelta | None:
    """Off together with the regular scans: then only the owner starts one."""
    interval = rescan_interval(db)

    return None if interval is None else min(interval, REACHABILITY_INTERVAL)


def _whole_library(_db: Session) -> Mapping[str, BaseModel]:
    # One scan for all sources: a file that moved between two of them is only recognised together.
    return {"library": ScanRequest(trigger="schedule")}


def _all_folders(_db: Session) -> Mapping[str, BaseModel]:
    return {"library": ReachabilityRequest()}


HANDLERS: list[JobHandler] = [
    JobHandler(
        kind=SCAN_KIND,
        payload=ScanRequest,
        resource="scan",
        run=run_scan,
        # One scan at a time, whatever it was asked about. A later one waits in the queue, not in a worker.
        exclusive=lambda _request: SCAN_KIND,
    ),
    JobHandler(kind=COMPARE_KIND, payload=CompareRequest, resource="media", run=run_comparison),
    JobHandler(kind=REACHABILITY_KIND, payload=ReachabilityRequest, resource="scan", run=check_reachability),
]

PERIODIC: list[PeriodicJob] = [
    PeriodicJob(kind=SCAN_KIND, interval=rescan_interval, payloads=_whole_library),
    PeriodicJob(kind=REACHABILITY_KIND, interval=_reachability_interval, payloads=_all_folders),
]
