"""Tells work that is busy from work that hangs, such as on a share that never answers.

Progress is measured, not guessed. While a tool such as FFmpeg runs for the work, only what that tool reads,
writes and computes counts: that we still ask how it is doing says nothing. Otherwise the work's own
thread is measured, and what it does with the database or reports through its context counts too.
"""

import os
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

from sqlalchemy import Engine, column, event, func, select, table
from sqlalchemy.pool import Pool

from runback.core.db import session_scope

PROCESSES = Path("/proc")

# Less than this may come from a tool that only writes to its log or wakes up to look at the clock.
LEAST_BYTES = 1024**2
LEAST_CPU_SECONDS = 1.0

# A process that was frozen, such as a computer that slept, did not watch: that time does not count.
LONGEST_STEP_SECONDS = 60.0

COPY_BLOCK_BYTES = 1024**2
# So that the last sync of a large file is short: it gives no sign while it waits for a slow disk.
SYNC_EVERY_BYTES = 64 * COPY_BLOCK_BYTES


# ---------------------------------------------------------------- measuring


@dataclass(frozen=True)
class Usage:
    """What a thread or a process did since it started."""

    moved_bytes: int = 0
    cpu_seconds: float = 0.0

    def is_well_past(self, earlier: "Usage") -> bool:
        return (
            self.moved_bytes - earlier.moved_bytes >= LEAST_BYTES
            or self.cpu_seconds - earlier.cpu_seconds >= LEAST_CPU_SECONDS
        )


@dataclass(frozen=True)
class Measured:
    own: Usage = Usage()
    # The tools that the thread started and that still run, by process id.
    tools: Mapping[int, Usage] = field(default_factory=dict)


def meter_of_this_thread() -> Callable[[], Measured]:
    """Measures the calling thread, also when another thread asks.

    Where the system does not tell these numbers, they stay zero and the signs of the work decide.
    """
    thread = PROCESSES / str(os.getpid()) / "task" / str(threading.get_native_id())

    def measure() -> Measured:
        children = _read(thread / "children").split()

        return Measured(_usage(thread), {int(child): _usage(PROCESSES / child) for child in children})

    return measure


def _usage(folder: Path) -> Usage:
    counters = dict(line.split(": ", 1) for line in _read(folder / "io").splitlines() if ": " in line)
    # The name of the program comes first, in brackets, and can hold spaces.
    fields = _read(folder / "stat").rpartition(")")[2].split()
    ticks = int(fields[11]) + int(fields[12]) if len(fields) > 12 else 0

    return Usage(
        moved_bytes=int(counters.get("rchar", 0)) + int(counters.get("wchar", 0)),
        cpu_seconds=ticks / os.sysconf("SC_CLK_TCK"),
    )


def _read(file: Path) -> str:
    try:
        return file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        # It ended just now, or the system does not have this file.
        return ""


# ---------------------------------------------------------------- watching


class Watch:
    """How long the work of one thread has made no progress. Made by that thread, asked by another."""

    def __init__(
        self,
        measure: Callable[[], Measured] | None = None,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self.thread_id = threading.get_ident()
        self.silent_seconds = 0.0
        self._measure = measure or meter_of_this_thread()
        self._now = now
        self._signs = 0
        self._signs_before = 0
        self._before = self._measure()
        self._looked_at = now()

    def sign(self) -> None:
        """The work reached a next step."""
        self._signs += 1

    def look(self) -> bool:
        """Whether there was progress since the last time there was."""
        now = self._now()
        step = min(now - self._looked_at, LONGEST_STEP_SECONDS)
        self._looked_at = now
        measured = self._measure()
        signs = self._signs

        if not self._is_progress(measured, signs):
            self.silent_seconds += step
            return False

        self._before = measured
        self._signs_before = signs
        self.silent_seconds = 0.0

        return True

    def excuse(self) -> None:
        """Something else explains the silence, such as a long statement in the database."""
        self.silent_seconds = 0.0

    def _is_progress(self, measured: Measured, signs: int) -> bool:
        if measured.tools.keys() != self._before.tools.keys():
            return True

        if measured.tools:
            return any(usage.is_well_past(self._before.tools[pid]) for pid, usage in measured.tools.items())

        return signs != self._signs_before or measured.own.is_well_past(self._before.own)


# ---------------------------------------------------------------- signs of the work

_this_thread = threading.local()


def watch_this_thread(watch: Watch | None) -> None:
    """Signs from this thread go to `watch` from now on. None: to nobody."""
    _this_thread.watch = watch


def give_sign() -> None:
    """Says that the work of this thread goes on. Does nothing outside a job."""
    watch: Watch | None = getattr(_this_thread, "watch", None)

    if watch is not None:
        watch.sign()


def copy_with_signs(source: IO[bytes], copy: IO[bytes]) -> None:
    """Copies a file that may take hours, giving a sign after every block."""
    unsynced = 0

    while block := source.read(COPY_BLOCK_BYTES):
        copy.write(block)
        unsynced += len(block)

        if unsynced >= SYNC_EVERY_BYTES:
            copy.flush()
            os.fsync(copy.fileno())
            unsynced = 0

        give_sign()


# ---------------------------------------------------------------- the database


@event.listens_for(Engine, "before_cursor_execute")
def _statement_starts(
    _connection: Any, _cursor: Any, _statement: Any, _parameters: Any, _context: Any, _many: Any
) -> None:
    give_sign()


@event.listens_for(Engine, "after_cursor_execute")
def _statement_ended(
    _connection: Any, _cursor: Any, _statement: Any, _parameters: Any, _context: Any, _many: Any
) -> None:
    give_sign()


# By connection: the thread that uses it now, and the process of PostgreSQL at the other end.
_connections: dict[int, tuple[int, int]] = {}


@event.listens_for(Pool, "checkout")
def _connection_taken(connection: Any, record: Any, _proxy: Any) -> None:
    information = getattr(connection, "info", None)

    if information is not None:
        _connections[id(record)] = (threading.get_ident(), information.backend_pid)


@event.listens_for(Pool, "checkin")
def _connection_returned(_connection: Any, record: Any) -> None:
    _connections.pop(id(record), None)


def database_works_for(thread_id: int) -> bool:
    """Whether the database is busy with a statement of this thread: then the thread rightly waits."""
    backends = _backends_of(thread_id)

    if not backends:
        return False

    activity = table("pg_stat_activity", column("pid"), column("state"))

    with session_scope() as session:
        busy = session.scalar(
            select(func.count())
            .select_from(activity)
            .where(activity.c.pid.in_(backends), activity.c.state == "active")
        )

    return bool(busy)


def break_connections_of(thread_id: int) -> None:
    """Frees what a hanging thread holds in the database, such as the lock of the scans.

    Call it once its job was taken from it: nothing it still tries to save would be accepted anyway.
    """
    backends = _backends_of(thread_id)

    if not backends:
        return

    with session_scope() as session:
        for backend in backends:
            session.execute(select(func.pg_terminate_backend(backend)))


def _backends_of(thread_id: int) -> list[int]:
    return [backend for thread, backend in list(_connections.values()) if thread == thread_id]
