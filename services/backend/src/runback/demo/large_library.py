"""The large demo library: about 60 made-up games in 5,000 tiny files, over two shares and 11 years.

It exists to show how pages behave with a lot of everything. `plan_large_library` decides what there
is, always the same, and `write_files` makes it. A video is a still colour with very few frames, so
it is honest about its length and its size in pixels while staying around a kilobyte.
"""

import os
import random
import struct
import tempfile
import zlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from runback.demo.edge_cases_video import run_ffmpeg
from runback.demo.large_names import GAMES

ROOTS = ("Recordings", "Recordings-Archive")
YEARS = {"Recordings": range(2021, 2026), "Recordings-Archive": range(2015, 2021)}

TOTAL_FILES = 5000
PICTURE_FILES = 300
PDF_FILES = 80
OTHER_FILES = 120
COPIED_VIDEOS = 150
MIXED_FILES_PER_YEAR = 20

# The two folders that test long lists.
ONE_GAME_FOLDER_FILES = 900
MANY_GAMES_FOLDER_FILES = 600

# Same plan on every run and every machine.
SEED = 20_260_101
# A file system refuses a name of more than 255 bytes; letters of other scripts take up to 4 each.
LONGEST_NAME_BYTES = 240
FRAMES_PER_VIDEO = 3

Kind = Literal["video", "picture", "pdf", "other"]


@dataclass(frozen=True)
class VideoShape:
    seconds: int
    width: int
    height: int
    extension: str


SHAPES = (
    VideoShape(4, 64, 36, "mp4"),
    VideoShape(35, 64, 36, "mp4"),
    VideoShape(4 * 60, 1280, 720, "mp4"),
    VideoShape(18 * 60, 1280, 720, "mp4"),
    VideoShape(47 * 60, 1920, 1080, "mp4"),
    VideoShape(95 * 60, 1920, 1080, "mp4"),
    VideoShape(3 * 60 * 60 + 10 * 60, 1280, 720, "mkv"),
    VideoShape(6 * 60 * 60, 1920, 1080, "mkv"),
)
# How often each shape occurs: mostly sessions of some minutes, a few very short and very long.
SHAPE_WEIGHTS = (6, 12, 24, 24, 18, 10, 4, 2)


@dataclass(frozen=True)
class PlannedFile:
    """`serial` is what makes the bytes unlike any other file; a copy repeats the one it copies."""

    path: str
    kind: Kind
    serial: int
    modified_at: datetime
    shape: VideoShape | None = None


class _Planner:
    def __init__(self) -> None:
        self.random = random.Random(SEED)
        self.files: list[PlannedFile] = []
        self._paths: set[str] = set()
        self._serial = 0

    def add(self, folder: str, name: str, kind: Kind, shape: VideoShape | None = None) -> None:
        self._serial += 1
        year = next((int(part) for part in folder.split("/") if part.isdecimal()), 2024)
        modified_at = datetime(
            year,
            self.random.randint(1, 12),
            self.random.randint(1, 28),
            self.random.randint(0, 23),
            self.random.randint(0, 59),
            tzinfo=UTC,
        )
        extension = shape.extension if shape else name.rpartition(".")[2]
        stem = name if shape else name.rpartition(".")[0]
        path = self._free_path(folder, stem, extension)
        self.files.append(PlannedFile(path, kind, self._serial, modified_at, shape))

    def video(self, folder: str, game: str) -> None:
        shape = self.random.choices(SHAPES, SHAPE_WEIGHTS)[0]
        self.add(folder, self._video_name(folder, game), "video", shape)

    def copy(self, original: PlannedFile, folder: str) -> None:
        name = original.path.rpartition("/")[2]
        stem, _, extension = name.rpartition(".")
        path = self._free_path(folder, stem, extension)
        self.files.append(
            PlannedFile(path, original.kind, original.serial, original.modified_at, original.shape)
        )

    def _video_name(self, folder: str, game: str) -> str:
        year = next((part for part in folder.split("/") if part.isdecimal()), "2024")
        month = self.random.randint(1, 12)
        day = self.random.randint(1, 28)
        number = self.random.randint(1, 400)
        stamp = f"{year}-{month:02}-{day:02} {self.random.randint(0, 23):02}-{self.random.randint(0, 59):02}"

        return self.random.choice(
            (
                f"{stamp}-00",
                f"{game} {stamp}",
                f"{game} - Session {number:02}",
                f"{game} part {number % 12 + 1}",
                f"clip {number}",
                f"VID_{year}{month:02}{day:02}_{number:06}",
                f"{game} - the evening where nobody could find the way back out of the cellar {number}",
            )
        )

    def _free_path(self, folder: str, stem: str, extension: str) -> str:
        copy = 1

        while True:
            suffix = f".{extension}" if copy == 1 else f" ({copy}).{extension}"
            path = f"{folder}/{_shortened(stem, LONGEST_NAME_BYTES - len(suffix.encode()))}{suffix}"

            if path not in self._paths:
                self._paths.add(path)
                return path

            copy += 1


def _shortened(text: str, longest_bytes: int) -> str:
    return text.encode()[:longest_bytes].decode(errors="ignore").rstrip()


def plan_large_library() -> list[PlannedFile]:
    planner = _Planner()
    years = [f"{root}/{year}" for root in ROOTS for year in YEARS[root]]
    # Each game was played in one to four years, mostly side by side with others.
    homes = [
        (game, year) for game in GAMES for year in planner.random.sample(years, planner.random.randint(1, 4))
    ]

    _add_long_lists(planner)
    _add_mixed_evenings(planner, years)
    _add_documents_and_others(planner, homes)
    _add_loose_files(planner)

    # What is left are ordinary sessions in the folder of their game. Every home gets at least one.
    remaining = TOTAL_FILES - COPIED_VIDEOS - len(planner.files)

    for game, year in homes:
        planner.video(f"{year}/{game}", game)

    for _ in range(remaining - len(homes)):
        game, year = planner.random.choice(homes)
        run = planner.random.choices(("", "/Run 2", "/Run 3/Late nights"), (12, 3, 1))[0]
        planner.video(f"{year}/{game}{run}", game)

    _add_copies(planner)

    return planner.files


def _add_long_lists(planner: _Planner) -> None:
    for _ in range(ONE_GAME_FOLDER_FILES):
        planner.video(f"Recordings/2024/{GAMES[0]}/All clips", GAMES[0])

    for _ in range(MANY_GAMES_FOLDER_FILES):
        planner.video("Recordings-Archive/2018/Stream archive", planner.random.choice(GAMES))


def _add_mixed_evenings(planner: _Planner, years: Sequence[str]) -> None:
    for year in years:
        for _ in range(MIXED_FILES_PER_YEAR):
            planner.video(f"{year}/Mixed evenings", planner.random.choice(GAMES))


def _add_documents_and_others(planner: _Planner, homes: Sequence[tuple[str, str]]) -> None:
    for number in range(PICTURE_FILES):
        game, year = planner.random.choice(homes)
        planner.add(f"{year}/{game}/Screenshots", f"Screenshot {number + 1}.png", "picture")

    for number in range(PDF_FILES):
        game, year = planner.random.choice(homes)
        planner.add(f"{year}/{game}/Notes", f"{game} - notes {number + 1}.pdf", "pdf")

    for number in range(OTHER_FILES):
        game, year = planner.random.choice(homes)
        extension = planner.random.choice(("txt", "cfg", "log", "sav", "zip", "url"))
        planner.add(f"{year}/{game}", f"{game} {number + 1}.{extension}", "other")


def _add_loose_files(planner: _Planner) -> None:
    for root in ROOTS:
        planner.add(root, "Read me first.txt", "other")

        for number in range(5):
            planner.video(root, f"Unsorted {number + 1}")


def _add_copies(planner: _Planner) -> None:
    videos = [file for file in planner.files if file.kind == "video"]

    for original in planner.random.sample(videos, COPIED_VIDEOS):
        year = planner.random.choice(YEARS["Recordings-Archive"])
        planner.copy(original, f"Recordings-Archive/{year}/Backup of old disk")


# ---------------------------------------------------------------- writing


def write_files(
    folder: Path, files: Sequence[PlannedFile], before_each: Callable[[], None] = lambda: None
) -> None:
    """Writes below `folder`, which the caller has just made and which is not a share of recordings."""
    with tempfile.TemporaryDirectory() as temporary:
        shapes = {file.shape for file in files if file.shape is not None}
        templates = {shape: _make_template(Path(temporary), shape) for shape in shapes}

    for file in files:
        before_each()
        target = folder / file.path
        target.parent.mkdir(parents=True, exist_ok=True)
        # "x": never over a file that is there, and never through a link.
        with target.open("xb") as output:
            output.write(_bytes_of(file, templates))

        os.utime(target, (file.modified_at.timestamp(), file.modified_at.timestamp()))


def _make_template(folder: Path, shape: VideoShape) -> bytes:
    output = folder / f"{shape.seconds}-{shape.height}.{shape.extension}"
    rate = f"{FRAMES_PER_VIDEO}/{shape.seconds}"
    colour = f"color=c=0x1d4e5f:size={shape.width}x{shape.height}:rate={rate}"
    run_ffmpeg(
        [
            *("-f", "lavfi", "-i", colour, "-frames:v", str(FRAMES_PER_VIDEO)),
            *("-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-threads", "1"),
            # Drops the encoder's long note about itself, which would be most of the file.
            *("-bsf:v", "filter_units=remove_types=6"),
            *("-map_metadata", "-1", "-fflags", "+bitexact", "-flags:v", "+bitexact"),
            str(output),
        ]
    )

    return output.read_bytes()


def _bytes_of(file: PlannedFile, templates: dict[VideoShape, bytes]) -> bytes:
    if file.shape is not None:
        return templates[file.shape] + unique_tail(file.shape.extension, file.serial)

    if file.kind == "picture":
        return _picture(file.serial)

    if file.kind == "pdf":
        return _pdf(file.serial)

    return f"Made-up demo file {file.serial}.\n".encode()


def unique_tail(extension: str, serial: int) -> bytes:
    """Bytes that a player skips, added so that two videos are not the same file."""
    mark = f"runback-demo {serial}".encode()

    if extension == "mkv":
        # A "Void" element: its id, its length in one byte, its content.
        return bytes((0xEC, 0x80 | len(mark))) + mark

    # A "free" box of MP4: length, name, content.
    return struct.pack(">I4s", 8 + len(mark), b"free") + mark


def _picture(serial: int) -> bytes:
    """A 16 by 9 PNG in one colour that depends on the serial number."""
    width, height = 16, 9
    colour = bytes((serial % 251, serial * 7 % 251, serial * 13 % 251))
    rows = (b"\x00" + colour * width) * height

    def chunk(name: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"tEXt", f"Comment\x00demo {serial}".encode())
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def _pdf(serial: int) -> bytes:
    """One page with one line of text."""
    text = f"BT /F1 18 Tf 30 100 Td (Made-up notes, number {serial}) Tj ET".encode()
    objects = (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(text), text),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    )
    document = bytearray(b"%PDF-1.4\n")
    offsets = []

    for number, body in enumerate(objects, start=1):
        offsets.append(len(document))
        document += b"%d 0 obj\n%s\nendobj\n" % (number, body)

    table = len(document)
    document += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    document += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    document += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, table)

    return bytes(document)
