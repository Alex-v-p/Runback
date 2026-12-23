"""The one place that reads the wall clock, so times are always UTC and easy to replace in a test."""

from datetime import UTC, datetime


def now() -> datetime:
    return datetime.now(UTC)
