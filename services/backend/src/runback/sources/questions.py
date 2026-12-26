"""The question about a folder in which too much changed, and the answer of the owner."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.activity.service import OWNER, find_unanswered, record
from runback.core.errors import Conflict, NotFound
from runback.jobs.models import Job
from runback.sources.models import (
    Dataset,
    ScanRun,
)
from runback.sources.scan_requests import ScanRequest, request_scan

# The history entry of a question. The answer, or the return of the files, names it.
QUESTION_ACTION = "scan.needs_confirmation"


def confirm_question(db: Session, run_id: UUID) -> Job:
    """The owner says that the files a scan missed are really gone. The job looks again first."""
    run = db.get(ScanRun, run_id)

    if run is None:
        raise NotFound("This scan does not exist.", code="scan_not_found")

    latest = open_question(db, run.dataset_id)

    if run.state != "needs_confirmation" or latest is None or lost_entries(latest) != lost_entries(run):
        raise Conflict(
            "This changed since the question was asked. Reload to see how it is now.",
            code="question_outdated",
        )

    if unread := unread_paths(latest):
        raise Conflict(
            f"Runback could not read {_in_words(unread)}, so it cannot tell which files are really gone. "
            "Make that readable, scan again, and answer then.",
            code="scan_incomplete",
        )

    dataset = db.get_one(Dataset, run.dataset_id)
    question = find_unanswered(db, "dataset", dataset.id, [QUESTION_ACTION])
    job = request_scan(db, ScanRequest(confirmed_run_id=run_id), by_owner=True)
    record(
        db,
        actor=OWNER,
        action="scan.confirmed",
        target_type="dataset",
        target_id=dataset.id,
        target_label=dataset.display_name,
        outcome="pending",
        summary=f"Confirmed that the missing files in {dataset.display_name} are really gone",
        changes={"scan_run_id": run_id, "files": len(lost_entries(run))},
        facts={
            "reason": (run.detail or {}).get("reason"),
            "gone": len(lost_entries(run)),
            "known_files": (run.detail or {}).get("known_files"),
        },
        answers_event_id=None if question is None else question.id,
        source="sources",
        correlation_id=job.correlation_id,
        idempotency_key=f"scan.confirmed:{job.id}",
    )

    return job


def open_question(db: Session, dataset_id: UUID) -> ScanRun | None:
    """The last finished scan of the dataset, when it ended in a question."""
    run = db.scalars(
        select(ScanRun)
        .where(ScanRun.dataset_id == dataset_id, ScanRun.state.not_in(("running", "cancelled")))
        .order_by(ScanRun.started_at.desc(), ScanRun.id.desc())
        .limit(1)
    ).one_or_none()

    return run if run is not None and run.state == "needs_confirmation" else None


def lost_entries(run: ScanRun) -> frozenset[UUID]:
    return frozenset(UUID(entry_id) for entry_id in (run.detail or {}).get("lost", ()))


def unread_paths(run: ScanRun) -> list[str]:
    """What kept the scan behind a question from being complete. Until it is, no answer can be used."""
    return list((run.detail or {}).get("unread", ()))


def _in_words(paths: list[str]) -> str:
    return paths[0] if len(paths) == 1 else f"{paths[0]} and {len(paths) - 1} more"
