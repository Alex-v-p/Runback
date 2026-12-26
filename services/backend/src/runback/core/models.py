from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import CheckConstraint, SmallInteger, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from runback.core import clock
from runback.core.db import Base, Json
from runback.core.enums import one_of

INSTALLATION_ROW_ID = 1

RequestState = Literal["running", "done"]


class AppSetting(Base):
    __tablename__ = "app_setting"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(default=clock.now, onupdate=clock.now)


class Installation(Base):
    """This installation, and the last backup that was put back in it. One row, and part of every backup.

    Without a row the installation has no number yet. Every store of files has a marker with the number; a
    store with another one, or without, counts as away.
    """

    __tablename__ = "installation"

    id: Mapped[int] = mapped_column(
        SmallInteger, primary_key=True, autoincrement=False, default=INSTALLATION_ROW_ID
    )
    # Never changes. After a restore, the one from the backup holds.
    number: Mapped[UUID]
    created_at: Mapped[datetime] = mapped_column(default=clock.now)
    # How often a backup was put back. What a check found counts as certain only when this number held when it
    # began. Times can't tell that: the clock may have been ahead once.
    restores: Mapped[int] = mapped_column(default=0)
    # The last time, for the texts. NULL: never.
    restored_at: Mapped[datetime | None]
    # That backup: its `backup_run`, and when it was made. Not a foreign key: a backup need not hold the
    # record of itself.
    restored_backup_id: Mapped[UUID | None]
    restored_backup_made_at: Mapped[datetime | None]

    __table_args__ = (CheckConstraint("id = 1", name="single_installation"),)


class RequestResult(Base):
    """The answer to a request that changed something, for when the same request is sent again.

    Kept for 15 minutes. A request that failed or was refused leaves nothing, so its number may run again.
    """

    __tablename__ = "request_result"

    # The number the browser made for it.
    id: Mapped[UUID] = mapped_column(primary_key=True)
    route: Mapped[str] = mapped_column(Text)
    # A keyed hash, because the contents may hold a password. The key is never in the database.
    body_hash: Mapped[str] = mapped_column(Text)
    state: Mapped[RequestState] = mapped_column(Text, default="running")
    status_code: Mapped[int | None]
    answer: Mapped[Json | None]
    created_at: Mapped[datetime] = mapped_column(default=clock.now, index=True)
    finished_at: Mapped[datetime | None]

    __table_args__ = (one_of("state", RequestState),)
