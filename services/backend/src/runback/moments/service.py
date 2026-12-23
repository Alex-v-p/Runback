"""Moments are stored once. Bookmarks, search and recaps point at the same row."""

from collections.abc import Mapping
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from runback.core import clock
from runback.moments.models import Moment


def find_or_create_owner_moment(
    db: Session, *, recording_id: UUID, content_id: UUID, start_ms: int, same_places: Mapping[UUID, int]
) -> Moment:
    """The owner's moment at this instant, made when there is none.

    `same_places` holds the instant in every copy with a checked alignment (by content), so marking
    the same second in another copy finds the moment that is there already. The caller holds a lock
    on the recording, so two requests cannot both find nothing.
    """
    places = {**same_places, content_id: start_ms}
    existing = db.scalar(
        select(Moment)
        .where(
            Moment.origin == "owner",
            Moment.deleted_at.is_(None),
            or_(
                *(
                    and_(Moment.content_id == place_id, Moment.start_ms == place_ms)
                    for place_id, place_ms in places.items()
                )
            ),
        )
        .order_by(Moment.id)
        .limit(1)
    )

    if existing is not None:
        return existing

    moment = Moment(recording_id=recording_id, content_id=content_id, start_ms=start_ms, origin="owner")
    db.add(moment)
    db.flush()

    return moment


def remove_unused_owner_moment(db: Session, moment: Moment) -> bool:
    """Called by the last thing that used the moment. A suggested moment stays: it was not made by it.

    Whatever starts to use moments besides bookmarks has to be checked here first.
    """
    if moment.origin != "owner" or moment.deleted_at is not None:
        return False

    moment.deleted_at = clock.now()

    return True


def restore_moment(moment: Moment) -> None:
    moment.deleted_at = None


def move_moment(moment: Moment, *, recording_id: UUID, content_id: UUID) -> None:
    """To another version of the file, at the same position. Only when the owner asks for it."""
    moment.recording_id = recording_id
    moment.content_id = content_id
