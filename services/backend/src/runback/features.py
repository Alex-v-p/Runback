"""Every feature the app is made of. Adding a feature package means adding it here, nowhere else.

A feature's routes need a session unless they are in `PUBLIC_ROUTERS`.
"""

from fastapi import APIRouter

from runback.activity import jobs as activity_jobs
from runback.activity import models as activity_models
from runback.activity import routes as activity_routes
from runback.auth import jobs as auth_jobs
from runback.auth import models as auth_models
from runback.auth import routes as auth_routes
from runback.backup import models as backup_models
from runback.core import models as core_models
from runback.demo import jobs as demo_jobs
from runback.demo import models as demo_models
from runback.demo import routes as demo_routes
from runback.documents import jobs as documents_jobs
from runback.documents import models as documents_models
from runback.documents import routes as documents_routes
from runback.documents import service as documents_service
from runback.games import jobs as games_jobs
from runback.games import models as games_models
from runback.games import routes_checkup as games_routes_checkup
from runback.games import routes_copies as games_routes_copies
from runback.games import routes_playthroughs as games_routes_playthroughs
from runback.games import routes_reading as games_routes_reading
from runback.games import routes_rules as games_routes_rules
from runback.games import service as games_service
from runback.jobs import jobs as jobs_jobs
from runback.jobs import models as jobs_models
from runback.jobs import routes as jobs_routes
from runback.jobs.contracts import JobHandler, PeriodicJob
from runback.library import jobs as library_jobs
from runback.library import models as library_models
from runback.library import routes_bookmarks as library_routes_bookmarks
from runback.library import routes_carry_over as library_routes_carry_over
from runback.library import routes_folders as library_routes_folders
from runback.library import routes_games as library_routes_games
from runback.library import routes_items as library_routes_items
from runback.library import routes_notes as library_routes_notes
from runback.library import routes_playback as library_routes_playback
from runback.library import routes_search as library_routes_search
from runback.library import routes_undo as library_routes_undo
from runback.media import jobs as media_jobs
from runback.media import models as media_models
from runback.media import routes as media_routes
from runback.media import service as media_service
from runback.media.contracts import VideoCheckedListener
from runback.moments import jobs as moments_jobs
from runback.moments import models as moments_models
from runback.moments import routes as moments_routes
from runback.sources import jobs as sources_jobs
from runback.sources import models as sources_models
from runback.sources import routes_availability as sources_routes_availability
from runback.sources import routes_files as sources_routes_files
from runback.sources import routes_questions as sources_routes_questions
from runback.sources import routes_scans as sources_routes_scans
from runback.sources import routes_sources as sources_routes_sources
from runback.sources.contracts import ContentListener

# Importing the models registers their tables on `Base.metadata`, which Alembic compares with.
MODEL_MODULES = (
    core_models,
    auth_models,
    activity_models,
    jobs_models,
    sources_models,
    media_models,
    documents_models,
    games_models,
    moments_models,
    library_models,
    backup_models,
    demo_models,
)

ROUTERS: list[APIRouter] = [
    auth_routes.router,
    activity_routes.router,
    jobs_routes.router,
    sources_routes_scans.router,
    sources_routes_availability.router,
    sources_routes_questions.router,
    sources_routes_files.router,
    # Last: `/sources/{source_id}` would also catch `/sources/matches` and the like.
    sources_routes_sources.router,
    media_routes.router,
    documents_routes.router,
    games_routes_reading.router,
    games_routes_rules.router,
    games_routes_playthroughs.router,
    games_routes_copies.router,
    games_routes_checkup.router,
    moments_routes.router,
    library_routes_folders.router,
    library_routes_items.router,
    library_routes_carry_over.router,
    library_routes_games.router,
    library_routes_playback.router,
    library_routes_search.router,
    library_routes_bookmarks.router,
    library_routes_notes.router,
    library_routes_undo.router,
    demo_routes.router,
]

PUBLIC_ROUTERS: list[APIRouter] = [
    auth_routes.public_router,
]

JOB_HANDLERS: list[JobHandler] = [
    *auth_jobs.HANDLERS,
    *activity_jobs.HANDLERS,
    *jobs_jobs.HANDLERS,
    *sources_jobs.HANDLERS,
    *media_jobs.HANDLERS,
    *documents_jobs.HANDLERS,
    *games_jobs.HANDLERS,
    *moments_jobs.HANDLERS,
    *library_jobs.HANDLERS,
    *demo_jobs.HANDLERS,
]

PERIODIC_JOBS: list[PeriodicJob] = [
    *auth_jobs.PERIODIC,
    *activity_jobs.PERIODIC,
    *jobs_jobs.PERIODIC,
    *sources_jobs.PERIODIC,
    *media_jobs.PERIODIC,
    *documents_jobs.PERIODIC,
    *games_jobs.PERIODIC,
    *moments_jobs.PERIODIC,
    *library_jobs.PERIODIC,
    *demo_jobs.PERIODIC,
]

CONTENT_LISTENERS: list[ContentListener] = [
    media_service.on_content_ready,
    documents_service.on_content_ready,
    games_service.on_content_ready,
]

VIDEO_CHECKED_LISTENERS: list[VideoCheckedListener] = [
    games_service.on_video_checked,
]
