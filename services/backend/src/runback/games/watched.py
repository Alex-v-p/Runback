"""What stays known about watching a recording, whatever happens to the place in it."""

from collections.abc import Collection
from uuid import UUID

from sqlalchemy import update
from sqlalchemy.orm import Session

from runback.games.models import Recording


def mark_finished(db: Session, recording_ids: Collection[UUID]) -> None:
    """These were watched to their end. There is no way back: see `Recording.ever_finished`."""
    db.execute(
        update(Recording)
        .where(Recording.id.in_(recording_ids), Recording.ever_finished.is_(False))
        .values(ever_finished=True)
    )
