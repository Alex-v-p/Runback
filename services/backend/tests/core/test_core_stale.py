from datetime import UTC, datetime

import pytest

from runback.core.errors import Conflict, ExistingAnswer
from runback.core.stale import require_seen_version


def test_a_save_on_the_present_version_passes():
    require_seen_version(3, 3)


def test_a_save_on_an_older_version_is_refused_with_what_came_first():
    changed_at = datetime(2026, 5, 1, 15, 47, tzinfo=UTC)

    with pytest.raises(Conflict) as refusal:
        require_seen_version(2, 3, changed_at=changed_at, device="Firefox on Linux")

    assert refusal.value.code == "changed_elsewhere"
    assert refusal.value.answered == ExistingAnswer(device="Firefox on Linux", answered_at=changed_at)
