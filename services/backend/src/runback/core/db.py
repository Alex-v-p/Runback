"""The declarative base, the engine and the two ways to get a session."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

import psycopg
from fastapi import Depends
from sqlalchemy import Connection, DateTime, Engine, ExceptionContext, MetaData, Uuid, create_engine, event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

Json = dict[str, Any]


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "pk": "pk_%(table_name)s",
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
        }
    )
    type_annotation_map = {  # noqa: RUF012 (SQLAlchemy reads this attribute)
        datetime: DateTime(timezone=True),
        UUID: Uuid(),
        Json: JSONB(none_as_null=True),
    }


_sessions: sessionmaker[Session] = sessionmaker(expire_on_commit=False)


def create_database_engine(url: str) -> Engine:
    # The timeout keeps a request from hanging for minutes when the database host is unreachable.
    # hide_parameters: a logged SQL error must not repeat search words, note text or token hashes.
    engine = create_engine(url, pool_pre_ping=True, hide_parameters=True, connect_args={"connect_timeout": 5})
    event.listen(engine, "handle_error", _drop_quoted_values)

    return engine


def _drop_quoted_values(context: ExceptionContext) -> None:
    """Leaves out the DETAIL that PostgreSQL adds to an error: it quotes the row or key it refused."""
    error = context.original_exception

    if not isinstance(error, psycopg.Error) or error.diag.message_primary is None:
        return

    error.args = (error.diag.message_primary,)

    if context.sqlalchemy_exception is not None:
        context.sqlalchemy_exception.args = (f"({type(error).__name__}) {error.diag.message_primary}",)


def configure_database(bind: Engine | Connection) -> None:
    """Called once when a process starts. Tests pass a connection that holds an open transaction."""
    options: dict[str, Any] = {"bind": bind}

    if isinstance(bind, Connection):
        options["join_transaction_mode"] = "create_savepoint"

    _sessions.configure(**options)


def new_session() -> Session:
    return _sessions()


@contextmanager
def session_scope() -> Iterator[Session]:
    """One transaction: commits at the end of the block, rolls back when it raises."""
    with new_session() as session, session.begin():
        yield session


# Run inside a transaction that is about to save what a request changed, so that what they write is
# saved exactly when the change is. `request_results` registers one.
change_hooks: list[Callable[[Session], None]] = []


def about_to_save(session: Session) -> None:
    for hook in change_hooks:
        hook(session)


def get_db() -> Iterator[Session]:
    with session_scope() as session:
        yield session

        # Not reached when the request raised.
        about_to_save(session)


# scope="function": the commit happens before the response is sent. With FastAPI's default the client
# could be told "saved" before a commit that then fails.
DbSession = Annotated[Session, Depends(get_db, scope="function")]
