"""Reading image files with Pillow, with limits against files that unpack to enormous pictures."""

import re
from dataclasses import dataclass
from datetime import datetime
from typing import BinaryIO

from PIL import Image, ImageOps

# A small file can declare a picture that needs gigabytes. Checked on the header, before decoding.
MAX_PIXELS = 80_000_000
MAX_FILE_BYTES = 200 * 1024 * 1024

# Named explicitly: some of Pillow's other readers start external programs (EPS runs Ghostscript).
PILLOW_FORMATS = ("PNG", "JPEG", "GIF", "WEBP", "BMP", "TIFF")

THUMBNAIL_SIZE = 480

EXIF_ORIENTATION = 0x0112
EXIF_DETAILS_BLOCK = 0x8769
EXIF_TAKEN_AT = 0x9003
EXIF_TAKEN_OFFSET = 0x9011

OFFSET_TEXT = re.compile(r"([+-])(\d{2}):(\d{2})")


class BrokenImage(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(code)

        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class ImageFacts:
    format: str
    # As shown, so after turning the picture the way its orientation tag says.
    width: int
    height: int
    orientation: int | None
    # Wall-clock time as written in the file. It usually names no time zone.
    taken_local: datetime | None
    taken_utc_offset_minutes: int | None


def open_upright(file: BinaryIO, *, max_side: int | None = None) -> tuple[ImageFacts, Image.Image]:
    """The facts of the image and its decoded first frame, turned upright.

    `max_side` lets a JPEG be decoded at a reduced size when only a small picture is needed.
    """
    try:
        with Image.open(file, formats=PILLOW_FORMATS) as image:
            if image.width * image.height > MAX_PIXELS:
                raise BrokenImage("too_large", "This picture is too large to open safely.")

            exif = image.getexif()
            orientation = _orientation(exif.get(EXIF_ORIENTATION))
            turned = orientation in (5, 6, 7, 8)
            details = exif.get_ifd(EXIF_DETAILS_BLOCK)
            facts = ImageFacts(
                format=image.format or "unknown",
                width=image.height if turned else image.width,
                height=image.width if turned else image.height,
                orientation=orientation,
                taken_local=_taken_local(details.get(EXIF_TAKEN_AT)),
                taken_utc_offset_minutes=_offset_minutes(details.get(EXIF_TAKEN_OFFSET)),
            )

            if max_side is not None:
                image.draft("RGB", (max_side, max_side))

            image.load()
            upright = ImageOps.exif_transpose(image)
    except BrokenImage:
        raise
    except Image.DecompressionBombError as error:
        raise BrokenImage("too_large", "This picture is too large to open safely.") from error
    except Exception as error:
        # Pillow raises many different types for damaged data.
        raise BrokenImage("damaged", "This picture is damaged or incomplete.") from error

    return facts, upright


def flatten(image: Image.Image) -> Image.Image:
    """An RGB copy, with transparent parts on white."""
    if image.mode not in ("RGBA", "LA", "PA") and "transparency" not in image.info:
        return image.convert("RGB")

    layered = image.convert("RGBA")
    background = Image.new("RGBA", layered.size, "white")

    return Image.alpha_composite(background, layered).convert("RGB")


def _orientation(value: object) -> int | None:
    return value if isinstance(value, int) and 1 <= value <= 8 else None


def _taken_local(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None

    try:
        return datetime.strptime(value.strip("\0 "), "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None


def _offset_minutes(value: object) -> int | None:
    match = OFFSET_TEXT.fullmatch(value.strip("\0 ")) if isinstance(value, str) else None

    if match is None:
        return None

    sign, hours, minutes = match.groups()
    total = int(hours) * 60 + int(minutes)

    return -total if sign == "-" else total
