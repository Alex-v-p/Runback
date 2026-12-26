"""A scan together with the features that take over from it: reading files, games and the library."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from runback import features
from runback.documents.models import DocumentInfo, ImageInfo
from runback.games import service as games_service
from runback.games.models import CopyCandidate, GameAssignment, Recording
from runback.jobs.models import Job
from runback.media.models import MediaProbe
from runback.sources import matches
from runback.sources.service import announce_content_ready
from tests.sources.conftest import RUN_A, SESSION_2, SESSION_10, Library

# Read before the fixtures replace them.
REAL_LISTENERS = list(features.CONTENT_LISTENERS)


@pytest.fixture
def full_library(shares: Library, monkeypatch: pytest.MonkeyPatch) -> Library:
    """Scanned, with all the work that follows from it."""
    monkeypatch.setattr(features, "CONTENT_LISTENERS", REAL_LISTENERS)
    monkeypatch.setattr(games_service, "VIDEO_CHECKED_DELAY", timedelta(0))
    shares.scan()

    return shares


def failed_jobs(library: Library) -> list[tuple[str, str | None, str | None]]:
    jobs = library.db.scalars(select(Job).where(Job.state != "succeeded"))

    return [(job.kind, job.error_code, job.error_detail) for job in jobs]


def test_a_scan_hands_every_file_to_the_feature_that_reads_it(full_library: Library):
    db = full_library.db
    contents = set(db.scalars(select(MediaProbe.content_id)))

    assert failed_jobs(full_library) == []
    assert full_library.content_of(SESSION_2).id in contents
    assert db.scalar(select(func.count()).select_from(Recording)) == len(contents)
    assert db.scalar(select(func.count()).select_from(ImageInfo))
    assert db.scalar(select(func.count()).select_from(DocumentInfo))
    assignment = db.get_one(GameAssignment, full_library.entry_id(SESSION_2))
    assert assignment.game_id is not None


def test_a_first_scan_suggests_the_copy_once_the_lengths_are_known(full_library: Library):
    original = full_library.content_of(SESSION_10).id
    smaller_copy = full_library.content_of(f"{RUN_A}/Mobile/Session 10.mp4").id

    [candidate] = full_library.db.scalars(select(CopyCandidate))

    assert {candidate.content_id, candidate.other_content_id} == {original, smaller_copy}
    assert candidate.state == "suggested"


def test_a_joined_folder_is_listed_once(full_library: Library, signed_in_client: TestClient):
    library = full_library
    library.move("Recordings/2024", "Recordings/2024 old")
    library.scan()
    [group] = matches.by_folder(library.db)
    matches.decide(library.db, group.match_ids, "accepted", announce_content_ready)
    library.work()

    def names(**filters: str) -> list[str]:
        response = signed_in_client.get("/api/library/items", params=filters)
        assert response.status_code == 200, response.text

        return [item["name"] for item in response.json()["items"]]

    assert failed_jobs(library) == []
    assert names(availability="missing") == []
    assert len(names(kind="file")) == library.count()
