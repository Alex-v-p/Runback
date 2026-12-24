"""What the sources API sends about a scan that waits for the owner."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from runback.sources.models import (
    ScanRun,
)
from runback.sources.questions import unread_paths


class ScanQuestionOut(BaseModel):
    """The scan found something that looks wrong and changed nothing. The owner can confirm it."""

    scan_run_id: UUID
    reason: Literal["empty", "most_files_gone"]
    gone: int
    known_files: int
    examples: list[str]
    is_other_disk: bool
    # Paths that could not be read. While there are any, the question cannot be confirmed.
    unread: list[str]
    asked_at: datetime


def question_out(run: ScanRun) -> ScanQuestionOut:
    detail = run.detail or {}

    return ScanQuestionOut(
        scan_run_id=run.id,
        reason=detail["reason"],
        gone=len(detail["lost"]),
        known_files=detail["known_files"],
        examples=detail["examples"],
        is_other_disk=detail["is_other_disk"],
        unread=unread_paths(run),
        asked_at=run.started_at,
    )
