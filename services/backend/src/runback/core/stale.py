"""The "changed since" check (D67): a save says which version it was made on; a newer one refuses it.

The one exception is the place in a video, where the last write wins and none of this is used.
"""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from runback.core.errors import Conflict, ExistingAnswer

CHANGED_ELSEWHERE_CODE = "changed_elsewhere"


def require_seen_version(
    seen: int,
    current: int,
    *,
    changed_at: datetime | None = None,
    device: str | None = None,
    ids: Sequence[UUID | str] = (),
) -> None:
    """Refuses a save made on another version than the one there is now.

    Read `current` under a row lock (`with_for_update`) in the transaction that saves, or two saves can
    both pass.
    """
    if seen != current:
        raise changed_elsewhere(changed_at=changed_at, device=device, ids=ids)


def changed_elsewhere(
    *,
    changed_at: datetime | None = None,
    device: str | None = None,
    label: str | None = None,
    ids: Sequence[UUID | str] = (),
    detail: str = "This changed on another device. Nothing was saved over it.",
) -> Conflict:
    """The refusal itself, for a check that has no version number. Raise what this returns.

    `device` and `changed_at` are of the change that came first, when the caller knows them.
    """
    answered = None

    if changed_at is not None or device is not None or label is not None:
        answered = ExistingAnswer(label=label, device=device, answered_at=changed_at)

    return Conflict(
        detail,
        code=CHANGED_ELSEWHERE_CODE,
        title="This changed on another device",
        ids=ids,
        answered=answered,
    )
