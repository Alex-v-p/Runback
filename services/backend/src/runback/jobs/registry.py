"""Finds the handler of a job kind among those listed in `runback.features`."""

from runback.jobs.contracts import JobHandler


def find_handler(kind: str) -> JobHandler | None:
    # Imported here: features.py imports every feature, and those import the jobs service.
    from runback.features import JOB_HANDLERS

    return next((handler for handler in JOB_HANDLERS if handler.kind == kind), None)


def is_periodic(kind: str) -> bool:
    from runback.features import PERIODIC_JOBS

    return any(periodic.kind == kind for periodic in PERIODIC_JOBS)
