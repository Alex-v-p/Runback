"""Videos for the media tests. Synthetic: the bundled demo clips and the generated edge cases."""

import shutil
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from runback.demo import edge_cases_video as edge_cases
from runback.media.ffmpeg import FFmpegTools
from runback.sources.local import LocalFileSource
from runback.sources.models import Content, Dataset, Entry, Source
from runback.sources.service import announce_content_ready
from tests.conftest import FIXTURES

SIGNAL_RIDGE = FIXTURES / "generated"
RUN_2 = SIGNAL_RIDGE / "source" / "run-2.mp4"
RUN_4_DAMAGED = SIGNAL_RIDGE / "source" / "run-4.mp4"
ARCHIVE = FIXTURES / "mixed-smb" / "shares" / "Recordings-Archive"
RECOVERED_MKV = ARCHIVE / "MedalTVTerrariadotnet200102031425.recovered-20010405.mkv"

# Long enough to be treated as a long recording, short enough for a test.
LONG_ENOUGH_SECONDS = 15 * 60


@pytest.fixture(scope="session")
def edge_library(tmp_path_factory: pytest.TempPathFactory) -> Path:
    library = tmp_path_factory.mktemp("edge-cases")

    with pytest.MonkeyPatch.context() as patch:
        clips = [
            replace(clip, seconds=LONG_ENOUGH_SECONDS) if clip.path == edge_cases.LONG_RECORDING else clip
            for clip in edge_cases.CLIPS
        ]
        patch.setattr(edge_cases, "CLIPS", clips)
        edge_cases.build_edge_case_videos(library)

    return library


def make_recording(folder: Path, name: str, seconds: int, *, held: str = "", sound: bool = True) -> Path:
    """A clip whose picture stands still while `held`, an FFmpeg expression of the time `t`, is true."""
    clip = edge_cases.Clip(
        name,
        seconds,
        hue=300,
        tones=(440,) if sound else (),
        picture_filter=f"select='not({held})'" if held else "",
        video_options=(*edge_cases.H264, "-fps_mode", "vfr"),
        audio_options=edge_cases.AAC if sound else (),
    )

    return edge_cases.make_clip(clip, folder)


def overwrite(video: Path, start: float, length: int | float) -> None:
    """Damages a file from `start`, a share of it, for a number of bytes or (as a float) a share."""
    data = bytearray(video.read_bytes())
    first = int(len(data) * start)
    count = length if isinstance(length, int) else int(len(data) * length)
    data[first : first + count] = bytes((index * 37 + 11) % 251 for index in range(count))
    video.write_bytes(data)


@pytest.fixture
def tools(stores: Path) -> FFmpegTools:
    return FFmpegTools(stores / "scratch")


@pytest.fixture
def library_source(db: Session) -> tuple[Source, Dataset]:
    source = Source(key="Videos", display_name="Videos", root_path="Videos", origin="demo", health="healthy")
    db.add(source)
    db.flush()

    dataset = Dataset(source_id=source.id, relative_path="", display_name="Videos", health="healthy")
    db.add(dataset)
    db.flush()

    return source, dataset


AddVideo = Callable[..., UUID]


@pytest.fixture
def add_video(db: Session, stores: Path, library_source: tuple[Source, Dataset]) -> AddVideo:
    """Puts a copy in the source and announces it, as the scanner does. Returns the content id."""
    source, dataset = library_source
    root = stores / "sources" / "Videos"
    root.mkdir()

    def add(original: Path, name: str | None = None) -> UUID:
        name = name or original.name
        shutil.copyfile(original, root / name)
        facts = LocalFileSource(root).stat(name)

        content = Content(
            media_kind="video",
            size_bytes=facts.size_bytes,
            fingerprint=uuid4().hex,
            fingerprint_kind="full",
        )
        db.add(content)
        db.flush()

        entry = Entry(
            source_id=source.id,
            dataset_id=dataset.id,
            kind="file",
            name=name,
            relative_path=name,
            name_key=name.casefold(),
            sort_key=name.casefold(),
            depth=1,
            media_kind="video",
            size_bytes=facts.size_bytes,
            modified_at=facts.modified_at,
            content_id=content.id,
            last_seen_generation=1,
        )
        db.add(entry)
        db.flush()

        announce_content_ready(db, content, entry)
        db.commit()

        return content.id

    return add


@pytest.fixture
def count(db: Session) -> Callable[[type], int]:
    return lambda model: db.scalar(select(func.count()).select_from(model)) or 0
