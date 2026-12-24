from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import CheckConstraint, Index, SmallInteger, Text
from sqlalchemy.orm import Mapped, mapped_column

from runback.core import clock
from runback.core.db import Base
from runback.core.enums import one_of
from runback.core.ids import new_id

OWNER_ID = 1

# Why a sign-in ended before its time. One that was not used or grew too old has no reason.
EndReason = Literal["sign_out", "other_device", "password_changed", "password_reset"]

# What was tried. Each purpose has its own budget of wrong tries.
AttemptPurpose = Literal["setup", "sign_in", "known_device", "password_change", "password_reset"]


class Owner(Base):
    """The single account. The CHECK on `id` makes a second one impossible."""

    __tablename__ = "owner"

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False, default=OWNER_ID)
    password_hash: Mapped[str] = mapped_column(Text)
    password_changed_at: Mapped[datetime] = mapped_column(default=clock.now)
    created_at: Mapped[datetime] = mapped_column(default=clock.now)

    __table_args__ = (CheckConstraint("id = 1", name="single_owner"),)


class AuthSession(Base):
    """A signed-in browser. Only hashes of its two tokens are stored."""

    __tablename__ = "auth_session"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    token_hash: Mapped[str] = mapped_column(Text, unique=True)
    csrf_token_hash: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=clock.now)
    last_seen_at: Mapped[datetime] = mapped_column(default=clock.now)
    expires_at: Mapped[datetime] = mapped_column(index=True)
    revoked_at: Mapped[datetime | None]
    end_reason: Mapped[EndReason | None] = mapped_column(Text)
    client_label: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (one_of("end_reason", EndReason),)


class KnownDevice(Base):
    """A browser in which the owner signed in before. It gives no access, only its own budget of tries."""

    __tablename__ = "known_device"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    token_hash: Mapped[str] = mapped_column(Text, unique=True)
    last_signed_in_at: Mapped[datetime] = mapped_column(default=clock.now)


class LoginAttempt(Base):
    __tablename__ = "login_attempt"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    purpose: Mapped[AttemptPurpose] = mapped_column(Text)
    # The address, or the id of a known device.
    client_key: Mapped[str] = mapped_column(Text)
    attempted_at: Mapped[datetime] = mapped_column(default=clock.now)
    succeeded: Mapped[bool]

    __table_args__ = (one_of("purpose", AttemptPurpose), Index(None, "client_key", "attempted_at"))
