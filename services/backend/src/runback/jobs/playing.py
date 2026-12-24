"""Whether the owner is watching something, so that heavy work can slow down."""

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.core import clock
from runback.library.models import PlaybackPosition

# A player saves its place more often than this while a video plays.
PLAYING_FOR = timedelta(seconds=30)


def something_plays(db: Session) -> bool:
    """True when a place in a video was saved in the last 30 seconds, on any device."""
    saved_lately = select(PlaybackPosition.content_id).where(
        PlaybackPosition.updated_at > clock.now() - PLAYING_FOR
    )

    return db.scalar(saved_lately.limit(1)) is not None
