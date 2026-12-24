"""Shared fixtures.

Which one to ask for:
- `client`: the app without a session. Needs no database until a route uses one.
- `db`: a session whose changes are rolled back after the test. The app, `session_scope` and
  `run_jobs` share its connection, so they see what the test flushed. The cheap default.
- `signed_in_client`: like `client`, with the owner's session and CSRF header, on top of `db`.
- `committed_database`: a private copy of the migrated database. Only for tests that need real
  commits: two connections at once, row locks, a second process. Do not combine it with `db`.
- `add_job_handler` and `run_jobs`: run background work inside the test.

Tests that use a database fixture get the `postgres` marker by themselves.
"""

import os
import sys
from collections.abc import Callable, Iterator
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, NullPool, create_engine, make_url, text
from sqlalchemy.orm import Session

from runback import features
from runback.activity import service as activity
from runback.activity.safety import safe_identifier
from runback.activity.words import has_words, kind_of
from runback.api.app import create_app
from runback.api.security import CSRF_HEADER, SESSION_COOKIE
from runback.auth.service import start_session
from runback.core.config import get_settings
from runback.core.db import configure_database, new_session
from runback.jobs.contracts import JobHandler
from runback.worker.loop import WorkerLoop

BACKEND_ROOT = Path(__file__).resolve().parent.parent
FIXTURES = BACKEND_ROOT.parent.parent / "docs" / "handover" / "fixtures"

STORE_NAMES = ("derived", "cache", "scratch", "exports", "saved", "demo_state")

TEST_DATABASE_VARIABLE = "RUNBACK_TEST_DATABASE_URL"
# A test that waits for its own lock fails instead of hanging the run.
FAIL_ON_LONG_LOCK = {"options": "-c lock_timeout=10s"}
UNUSED_DATABASE_URL = "postgresql+psycopg://nobody@database.invalid/none"


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    # First, so that `-m postgres` and `-m "not postgres"` already see the marker.
    for item in items:
        if "database_server" in getattr(item, "fixturenames", ()):
            item.add_marker(pytest.mark.postgres)


# ---------------------------------------------------------------- configuration


@pytest.fixture
def stores(tmp_path: Path) -> Path:
    """The folder that holds this test's `sources` root and writable stores."""
    folder = tmp_path / "runback"

    for name in ("sources", *STORE_NAMES):
        (folder / name).mkdir(parents=True)

    return folder


@pytest.fixture(autouse=True)
def settings_environment(stores: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Valid settings for every test. Change one with `monkeypatch.setenv` before it is first read."""
    for name in [name for name in os.environ if name.startswith("RUNBACK_")]:
        if name != TEST_DATABASE_VARIABLE:
            monkeypatch.delenv(name)

    monkeypatch.setenv("RUNBACK_MODE", "demo")
    monkeypatch.setenv("RUNBACK_DATABASE_URL", UNUSED_DATABASE_URL)
    monkeypatch.setenv("RUNBACK_SOURCES_ROOT", str(stores / "sources"))
    monkeypatch.setenv("RUNBACK_DEMO_FIXTURES_DIR", str(FIXTURES))

    for name in STORE_NAMES:
        monkeypatch.setenv(f"RUNBACK_{name.upper()}_DIR", str(stores / name))

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


# ---------------------------------------------------------------- the history


@pytest.fixture(autouse=True)
def every_event_has_a_sentence(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Whatever the app writes into the history during any test must have words and a kind.

    Looked at where all events pass, so an action that is put together while running counts as well. Events
    that a test records itself may have a made-up action.
    """
    check = safe_identifier
    unknown: set[tuple[str, str]] = set()

    def checked(field: str, value: str) -> str:
        if field == "action":
            recording = sys._getframe(1)
            caller = recording.f_back
            assert caller is not None
            path = Path(caller.f_code.co_filename).as_posix()

            # An undo follows the action that it takes back.
            if "/src/runback/" in path and not path.endswith("activity/undo.py"):
                outcome = recording.f_locals["outcome"]

                if not has_words(value, outcome) or kind_of(value) is None:
                    unknown.add((value, outcome))

        return check(field, value)

    monkeypatch.setattr(activity, "safe_identifier", checked)
    yield
    assert unknown == set(), "Give these a sentence and a kind in activity/words"


# ---------------------------------------------------------------- databases


class DatabaseServer:
    """Makes and removes databases with a unique name, so parallel test runs do not collide."""

    def __init__(self, url: str) -> None:
        self._url = make_url(url)
        # CREATE and DROP DATABASE cannot run inside a transaction.
        self._admin = create_engine(self._url, isolation_level="AUTOCOMMIT", poolclass=NullPool)

    def create(self, template: str | None = None) -> str:
        name = f"runback_test_{uuid4().hex}"

        with self._admin.connect() as connection:
            source = f' TEMPLATE "{template}"' if template else ""
            connection.execute(text(f'CREATE DATABASE "{name}"{source}'))

        return name

    def drop(self, name: str) -> None:
        with self._admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))

    def url(self, name: str) -> str:
        return self._url.set(database=name).render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def database_server() -> DatabaseServer:
    url = os.environ.get(TEST_DATABASE_VARIABLE)

    # Failing beats skipping: a run that forgot the database must not look green.
    if not url:
        pytest.fail(f'Set {TEST_DATABASE_VARIABLE}, or leave these tests out with -m "not postgres".')

    return DatabaseServer(url)


def migrate(connection: Connection) -> None:
    config = Config(BACKEND_ROOT / "alembic.ini")
    config.attributes["connection"] = connection
    command.upgrade(config, "head")


@pytest.fixture(scope="session")
def template_database(database_server: DatabaseServer) -> Iterator[str]:
    """Migrated once per run. Nothing may stay connected to it, or it cannot be copied."""
    name = database_server.create()
    engine = create_engine(database_server.url(name), poolclass=NullPool)

    with engine.connect() as connection:
        migrate(connection)

    yield name
    database_server.drop(name)


@pytest.fixture(scope="session")
def shared_engine(database_server: DatabaseServer, template_database: str) -> Iterator[Engine]:
    name = database_server.create(template_database)
    engine = create_engine(database_server.url(name), connect_args=FAIL_ON_LONG_LOCK)

    yield engine

    engine.dispose()
    database_server.drop(name)


@pytest.fixture
def db(shared_engine: Engine) -> Iterator[Session]:
    with shared_engine.connect() as connection:
        transaction = connection.begin()
        configure_database(connection)

        with new_session() as session:
            yield session

        transaction.rollback()


@pytest.fixture
def committed_database(
    database_server: DatabaseServer, template_database: str, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Engine]:
    name = database_server.create(template_database)
    monkeypatch.setenv("RUNBACK_DATABASE_URL", database_server.url(name))
    get_settings.cache_clear()

    engine = create_engine(database_server.url(name), connect_args=FAIL_ON_LONG_LOCK)
    configure_database(engine)

    yield engine

    engine.dispose()
    database_server.drop(name)


# ---------------------------------------------------------------- the app


@pytest.fixture
def client() -> TestClient:
    # https: browsers and this client only send Secure cookies over it.
    return TestClient(create_app(), base_url="https://runback.test")


@pytest.fixture
def signed_in_client(client: TestClient, db: Session) -> TestClient:
    issued = start_session(db, lifetime=timedelta(hours=1), client_label="test browser")
    db.commit()

    client.cookies.set(SESSION_COOKIE, issued.token)
    client.headers[CSRF_HEADER] = issued.csrf_token

    return client


# ---------------------------------------------------------------- background work


@pytest.fixture
def add_job_handler(monkeypatch: pytest.MonkeyPatch) -> Callable[[JobHandler], None]:
    """Registers a handler for this test only."""

    def add(handler: JobHandler) -> None:
        monkeypatch.setattr(features, "JOB_HANDLERS", [*features.JOB_HANDLERS, handler])

    return add


@pytest.fixture
def run_jobs(stores: Path) -> Callable[[], int]:
    """Runs the jobs that are due, also those queued on the way, and returns how many ran."""
    loop = WorkerLoop(
        name="test-worker",
        resources=["scan", "media", "cpu", "ai", "render"],
        scratch_root=stores / "scratch",
    )

    def run() -> int:
        count = 0

        while loop.run_once():
            count += 1

        return count

    return run
