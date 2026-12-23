"""Needs real connections: with one shared connection every lock is free."""

import pytest

from runback.core.db import session_scope
from runback.core.errors import Conflict
from runback.sources.locks import require_no_scan, scan_lock


class Waited(Exception):
    pass


def stop_waiting() -> None:
    raise Waited


def test_a_second_scan_waits_for_the_first(committed_database):
    with scan_lock(stop_waiting):
        with pytest.raises(Waited), scan_lock(stop_waiting):
            pass

        with pytest.raises(Conflict), session_scope() as db:
            require_no_scan(db)

    with scan_lock(stop_waiting):
        pass


def test_a_scan_waits_for_a_decision_that_is_being_saved(committed_database):
    with session_scope() as db:
        require_no_scan(db)

        with pytest.raises(Waited), scan_lock(stop_waiting):
            pass

    with scan_lock(stop_waiting):
        pass
