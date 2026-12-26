"""UUIDv7 ids: unique without coordination and roughly ordered by creation time."""

import secrets
import time
from uuid import UUID

NANOSECONDS_PER_MILLISECOND = 1_000_000


def new_id() -> UUID:
    """A UUIDv7 (RFC 9562). `uuid.uuid7` only exists from Python 3.14 on.

    The 12 bits after the millisecond hold the fraction of that millisecond, so ids made shortly
    after each other in one process still sort in the order they were made.
    """
    milliseconds, nanoseconds = divmod(time.time_ns(), NANOSECONDS_PER_MILLISECOND)
    fraction = (nanoseconds << 12) // NANOSECONDS_PER_MILLISECOND

    value = milliseconds << 80
    value |= 0x7 << 76
    value |= fraction << 64
    value |= 0b10 << 62
    value |= secrets.randbits(62)

    return UUID(int=value)
