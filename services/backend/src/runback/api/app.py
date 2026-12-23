"""The API process: `uvicorn --factory runback.api.app:create_app`."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import version
from typing import Any

from fastapi import FastAPI
from fastapi.routing import APIRoute

from runback.api import health
from runback.api.problems import (
    PROBLEM_MEDIA_TYPE,
    CorrelationMiddleware,
    Problem,
    install_problem_handlers,
)
from runback.api.security import SESSION_REQUIRED
from runback.core.config import get_settings
from runback.core.db import configure_database, create_database_engine, session_scope
from runback.core.library_mode import ensure_library_mode
from runback.core.logs import configure_logging
from runback.demo.service import ensure_sources_match_mode
from runback.features import PUBLIC_ROUTERS, ROUTERS

API_PREFIX = "/api"

# Requests carry small JSON only: recordings are never uploaded.
MAX_BODY_BYTES = 1024 * 1024


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    settings = get_settings()

    # Raises StartupRefused, like the check below. First: a wrong mount must not stamp the database.
    ensure_sources_match_mode(settings)

    engine = create_database_engine(settings.database_url.get_secret_value())
    configure_database(engine)

    # Raises StartupRefused, which ends the process before it serves anything.
    with session_scope() as session:
        ensure_library_mode(session, settings.mode)

    yield

    engine.dispose()


def create_app() -> FastAPI:
    """Needs no configuration or database until it starts, so the contract can be generated anywhere."""
    app = FastAPI(
        title="Runback",
        version=version("runback"),
        lifespan=lifespan,
        # The interactive docs would answer without a session.
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
        generate_unique_id_function=_operation_id,
        max_body_size=MAX_BODY_BYTES,
        responses={"default": {"model": Problem, "description": "The request failed."}},
    )
    app.add_middleware(CorrelationMiddleware)
    install_problem_handlers(app)

    for public_router in (health.public_router, *PUBLIC_ROUTERS):
        app.include_router(public_router, prefix=API_PREFIX)

    for router in (health.router, *ROUTERS):
        app.include_router(router, prefix=API_PREFIX, dependencies=SESSION_REQUIRED)

    return app


def openapi_document(app: FastAPI) -> dict[str, Any]:
    """The API contract. FastAPI describes every response as plain JSON; failures have their own type."""
    document = app.openapi()

    for path_item in document["paths"].values():
        for operation in path_item.values():
            failure = operation["responses"]["default"]
            failure["content"] = {PROBLEM_MEDIA_TYPE: failure["content"].pop("application/json")}

    return document


def _operation_id(route: APIRoute) -> str:
    # The function name, which the web client shows: `get_app_info`, `list_games`.
    return route.name
