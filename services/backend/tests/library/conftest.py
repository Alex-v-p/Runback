import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from runback.games.models import Game
from runback.sources.models import Entry, Source
from tests.conftest import FIXTURES
from tests.library.builder import LibraryBuilder

VIDEOS = {
    # duration, height: measured with ffprobe
    "Recordings/2024/Terraria/Run A/Session 2.mp4": (32_000, 270),
    "Recordings/2024/Terraria/Run A/Session 10.mp4": (32_000, 270),
    "Recordings/2024/Terraria/Run A/Mobile/Session 10.mp4": (32_000, 180),
    "Recordings/2025/Terraria/Run B/Session 2.mp4": (32_000, 270),
    "Recordings-Archive/2023/Minecraft/Session 2.mp4": (7_133, 270),
    "Recordings-Archive/MedalTVTerrariadotnet200102031425.recovered-20010405.mkv": (11_478, 270),
}
FIELD_NOTES = [
    "Field notes. The lookout stands east of the cabin.",
    "Hang the copper lantern at the\neast lookout before dusk.",
]


@dataclass
class Share:
    """The bundled share tree as a finished scan leaves it. Paths start with the source."""

    build: LibraryBuilder
    sources: dict[str, Source] = field(default_factory=dict)
    games: dict[str, Game] = field(default_factory=dict)

    def __getitem__(self, path: str) -> Entry:
        key, _, relative_path = path.partition("/")
        entry = self.build.find(self.sources[key], relative_path)
        assert entry is not None, path

        return entry


@pytest.fixture
def build(db: Session) -> LibraryBuilder:
    return LibraryBuilder(db)


@pytest.fixture
def share(build: LibraryBuilder) -> Share:
    # Only the paths: the manifest also holds expected search answers.
    manifest = json.loads((FIXTURES / "mixed-smb" / "manifest.json").read_text(encoding="utf-8"))
    directories: list[str] = manifest["directories"]
    files: list[str] = [item["path"] for item in manifest["files"]]
    share = Share(build)

    for path in directories:
        key, _, relative_path = path.partition("/")

        if relative_path == "":
            share.sources[key] = build.source(key)
        else:
            build.folder(share.sources[key], relative_path)

    for path in files:
        key, _, relative_path = path.partition("/")
        source = share.sources[key]

        if path in VIDEOS:
            duration_ms, height = VIDEOS[path]
            entry = build.video(source, relative_path, duration_ms=duration_ms, height=height)
            year = relative_path.split("/")[0]

            if year.isdigit():
                recording = build.recording(entry)
                recording.recorded_local = _first_day(int(year))
                recording.recorded_precision = "year"
                recording.recorded_origin = "year_folder"
        elif path.endswith(".pdf"):
            build.pdf(source, relative_path, FIELD_NOTES)
        elif path.endswith((".png", ".jpg")):
            build.image(source, relative_path)
        else:
            build.file(source, relative_path)

    share.games["Terraria"] = build.game(
        "Terraria",
        *(share[path] for path in [*directories, *files] if path.count("/") >= 2 and "/Terraria" in path),
    )
    share.games["Minecraft"] = build.game(
        "Minecraft",
        *(share[path] for path in [*directories, *files] if "/minecraft" in path.casefold()),
    )
    build.db.flush()

    return share


def _first_day(year: int) -> datetime:
    return datetime(year, 1, 1)


class Api:
    """The signed-in API, with the request checked and the JSON returned."""

    def __init__(self, client: TestClient) -> None:
        self.client = client

    def __call__(self, method: str, path: str, status: int | None = None, **options: Any) -> Any:
        response = self.client.request(method, f"/api/library{path}", **options)
        assert response.status_code in ((200, 204) if status is None else (status,)), response.text

        return response.json() if response.content else None

    def get(self, path: str, status: int | None = None, /, **params: Any) -> Any:
        given = {name: str(value) if isinstance(value, UUID) else value for name, value in params.items()}

        return self("GET", path, status, params=given)

    def names(self, path: str = "/items", **params: Any) -> list[str]:
        return [item["name"] for item in self.get(path, **params)["items"]]


@pytest.fixture
def api(signed_in_client: TestClient) -> Api:
    return Api(signed_in_client)
