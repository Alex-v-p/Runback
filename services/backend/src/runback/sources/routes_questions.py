"""The answer to a scan that waits for the owner."""

from uuid import UUID

from fastapi import APIRouter, status

from runback.core.db import DbSession
from runback.sources.questions import confirm_question
from runback.sources.schemas_scans import ScanJobOut

router = APIRouter(tags=["sources"])


@router.post("/sources/scans/{scan_run_id}/confirm", status_code=status.HTTP_202_ACCEPTED)
def confirm_scan(scan_run_id: UUID, db: DbSession) -> ScanJobOut:
    """The files that this scan missed are really gone. Runback looks again before it believes it."""
    return ScanJobOut.of(confirm_question(db, scan_run_id))
