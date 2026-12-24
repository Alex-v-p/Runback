from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import BigInteger, Text
from sqlalchemy.orm import Mapped, mapped_column

from runback.core import clock
from runback.core.db import Base
from runback.core.enums import one_of
from runback.core.ids import new_id

BackupState = Literal["running", "succeeded", "failed"]


class BackupRun(Base):
    """One run of the backup command on the server. Holds no path: that is the server's own business."""

    __tablename__ = "backup_run"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    state: Mapped[BackupState] = mapped_column(Text, default="running")
    started_at: Mapped[datetime] = mapped_column(default=clock.now, index=True)
    # Every minute. A run that is silent for 5 minutes counts as failed.
    last_reported_at: Mapped[datetime] = mapped_column(default=clock.now)
    finished_at: Mapped[datetime | None]
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    error_code: Mapped[str | None] = mapped_column(Text)
    error_detail: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (one_of("state", BackupState),)
