"""Getting the bytes of a file for a job, and saying why when that does not work."""

from pathlib import Path
from typing import BinaryIO
from uuid import UUID

from runback.jobs.contracts import JobContext, JobError, PermanentJobError, RetryableJobError
from runback.sources.contracts import ContentHandle, ContentUnavailable, FileSourceError, UnavailableReason
from runback.sources.service import REASON_BY_FILE_ERROR, open_content

CHUNK_BYTES = 4 * 1024 * 1024
CHUNKS_BETWEEN_STOP_CHECKS = 16

# These can pass by themselves within a few tries; the others need the owner or a scan first.
TEMPORARY_REASONS: tuple[UnavailableReason, ...] = ("offline", "unreadable")

UNAVAILABLE_DETAILS: dict[UnavailableReason, str] = {
    "offline": "The folder with this file is offline.",
    "denied": "The app is not allowed to read this file.",
    "unreadable": "The file could not be read.",
    "changed": "This file changed. It is read again after the next scan.",
    "missing": "This file is not there any more.",
    "unknown": "No location of this file is known.",
}


def open_for_job(context: JobContext, content_id: UUID) -> ContentHandle:
    try:
        with context.db() as db:
            handle = open_content(db, content_id)

        # A file can pass the checks and still refuse to open. That is not damage.
        handle.open().close()
    except ContentUnavailable as error:
        raise unavailable(error.reason) from error
    except FileSourceError as error:
        raise unavailable(REASON_BY_FILE_ERROR[error.code]) from error

    return handle


def copy_to_scratch(context: JobContext, handle: ContentHandle) -> Path:
    """A complete copy in the job's own folder.

    Readers cannot tell a damaged file from a connection that dropped halfway. With a complete copy,
    whatever they report is about the file itself.
    """
    target = context.scratch_dir / "original"

    try:
        source = handle.open()
    except FileSourceError as error:
        raise unavailable(REASON_BY_FILE_ERROR[error.code]) from error

    with source, target.open("wb") as copy:
        copied_bytes = 0
        chunk_count = 0

        while chunk := _read_chunk(source):
            # Outside the read: a full scratch disk is not a problem of the source.
            copy.write(chunk)
            copied_bytes += len(chunk)
            chunk_count += 1

            if copied_bytes > handle.facts.size_bytes:
                raise unavailable("changed")

            if chunk_count % CHUNKS_BETWEEN_STOP_CHECKS == 0:
                context.check_stop()

    require_unchanged(handle)

    if copied_bytes != handle.facts.size_bytes:
        raise unavailable("unreadable")

    return target


def require_unchanged(handle: ContentHandle) -> None:
    try:
        facts = handle.source.stat(handle.relative_path)
    except FileSourceError as error:
        raise unavailable(REASON_BY_FILE_ERROR[error.code]) from error

    if (facts.size_bytes, facts.modified_at) != (handle.facts.size_bytes, handle.facts.modified_at):
        raise unavailable("changed")


def unavailable(reason: UnavailableReason) -> JobError:
    kind = RetryableJobError if reason in TEMPORARY_REASONS else PermanentJobError

    return kind(f"file_{reason}", UNAVAILABLE_DETAILS[reason])


def _read_chunk(source: BinaryIO) -> bytes:
    try:
        return source.read(CHUNK_BYTES)
    except OSError as error:
        raise unavailable("unreadable") from error
