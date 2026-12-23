"""Reading two large files completely, when the owner wants to know whether they are the same."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy.orm import Session

from runback.activity.service import OWNER, record
from runback.core import clock
from runback.core.db import Json
from runback.core.errors import Conflict, NotFound
from runback.jobs.contracts import JobContext, PermanentJobError, RetryableJobError
from runback.jobs.models import Job
from runback.jobs.service import enqueue
from runback.sources.contracts import ContentUnavailable, FileSourceError
from runback.sources.fingerprints import FileChangedWhileReading, full_sha256
from runback.sources.models import Content, ContentMatch
from runback.sources.mounts import require_read_only_sources
from runback.sources.service import open_content

COMPARE_KIND = "sources.compare"


class CompareRequest(BaseModel):
    match_id: UUID


def request_comparison(db: Session, match_id: UUID) -> Job:
    match = db.get(ContentMatch, match_id)

    if match is None:
        raise NotFound("This suggestion no longer exists.", code="match_not_found")

    if match.reason != "possible_duplicate" or match.state != "suggested":
        raise Conflict("Only two files that are both here can be compared.", code="cannot_compare")

    job = enqueue(
        db,
        COMPARE_KIND,
        CompareRequest(match_id=match_id),
        dedupe_key=str(match_id),
        requested_by=OWNER,
        target_type="content_match",
        target_id=str(match_id),
    )
    record(
        db,
        actor=OWNER,
        action="match.comparison_requested",
        target_type="content_match",
        target_id=match_id,
        outcome="pending",
        summary="Asked for a full comparison of two files",
        source="sources",
        idempotency_key=f"match.comparison:{job.id}",
    )

    return job


def run_comparison(context: JobContext, request: CompareRequest) -> Json:
    require_read_only_sources()

    with context.db() as db:
        match = db.get(ContentMatch, request.match_id)

        if match is None or match.state != "suggested":
            return {"result": "not_needed"}

        content_ids = (match.content_id, match.other_content_id)
        sizes = [db.get_one(Content, content_id).size_bytes for content_id in content_ids]

    hashes = [
        _read(context, content_id, bytes_before=index * sizes[0], bytes_total=sum(sizes))
        for index, content_id in enumerate(content_ids)
    ]
    result: Literal["equal", "different"] = "equal" if hashes[0] == hashes[1] else "different"

    with context.db() as db:
        for content_id, sha256 in zip(content_ids, hashes, strict=True):
            db.get_one(Content, content_id).sha256 = sha256

        match = db.get(ContentMatch, request.match_id, with_for_update=True)

        # The owner may have decided meanwhile.
        if match is not None and match.state == "suggested":
            match.state = "accepted" if result == "equal" else "rejected"
            match.decided_at = clock.now()
            match.evidence = {**(match.evidence or {}), "full_comparison": result}

    return {"result": result}


def _read(context: JobContext, content_id: UUID, *, bytes_before: int, bytes_total: int) -> str:
    def report(bytes_read: int) -> None:
        # Every 256 MiB: often enough to stop quickly, without a database call for every block.
        if bytes_read % (256 * 1024 * 1024) == 0:
            context.check_stop()
            context.progress(bytes_before + bytes_read, bytes_total, unit="bytes", stage="comparing")

    context.check_stop()

    with context.db() as db:
        known = db.get_one(Content, content_id).sha256

        if known is not None:
            return known

        try:
            handle = open_content(db, content_id)
        except ContentUnavailable as error:
            raise RetryableJobError("file_unavailable", "One of the files cannot be read now.") from error

    try:
        return full_sha256(handle.source, handle.relative_path, handle.facts.size_bytes, report)
    except FileChangedWhileReading as error:
        raise RetryableJobError("file_changed", "One of the files changed while it was read.") from error
    except FileSourceError as error:
        if error.code in ("denied", "unsafe"):
            raise PermanentJobError("file_denied", "Runback may not read one of the files.") from error

        raise RetryableJobError("file_unreadable", "One of the files could not be read.") from error
