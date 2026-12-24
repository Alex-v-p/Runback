from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from runback.core import clock
from runback.core.db import Base, Json
from runback.core.enums import one_of

RequestState = Literal["running", "done"]


class AppSetting(Base):
    __tablename__ = "app_setting"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(default=clock.now, onupdate=clock.now)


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
