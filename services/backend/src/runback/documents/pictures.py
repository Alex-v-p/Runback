"""Decoding image files with Pillow.

Unknown files are decoded in a process of their own, see `picture_process`: a small file can unpack
to a picture that takes more memory than the worker has.
"""

import math
import re
from dataclasses import dataclass
from datetime import datetime
from typing import BinaryIO, cast

from PIL import Image, ImageOps

# A small file can declare a picture that needs gigabytes. Checked on the header, before decoding.
MAX_PIXELS = 80_000_000
MAX_FILE_BYTES = 200 * 1024 * 1024
# Pillow's WebP decoder needs far more memory per pixel than the others, and when it gets none it
# fails like it does on damaged data. About this much fits in `tools.MEMORY_LIMIT_BYTES`.
MAX_WEBP_PIXELS = 32_000_000
WEBP_HEADER_BYTES = 30

# Named explicitly: some of Pillow's other readers start external programs (EPS runs Ghostscript).
PILLOW_FORMATS = ("PNG", "JPEG", "GIF", "WEBP", "BMP", "TIFF")

THUMBNAIL_SIZE = 480

# Rows of the reduced picture that are made at a time.
BAND_ROWS = 64
HIGHEST_16_BIT = 65_535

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


def read_upright(file: BinaryIO, *, max_side: int) -> tuple[ImageFacts, Image.Image]:
    """The facts of the image, and its first frame as an upright RGB picture of at most `max_side`."""
    # Before Pillow sees the file: opening a WebP already takes the memory for the whole picture.
    if _webp_pixels(file) > MAX_WEBP_PIXELS:
        raise _too_large()

    try:
        with Image.open(file, formats=PILLOW_FORMATS) as image:
            if image.width * image.height > MAX_PIXELS:
                raise _too_large()

            facts = _read_facts(image)

            # Lets a JPEG be decoded at a reduced size. Other formats ignore it.
            image.draft("RGB", (max_side, max_side))
            image.load()

            small = _shrink(image, max_side)
            # Read again: the TIFF reader turns the picture itself while loading and drops the tag.
            small.getexif()[EXIF_ORIENTATION] = _orientation(image.getexif().get(EXIF_ORIENTATION)) or 1
            upright = ImageOps.exif_transpose(small)
    except BrokenImage:
        raise
    except (MemoryError, Image.DecompressionBombError) as error:
        raise _too_large() from error
    except Exception as error:
        # Pillow raises many different types for damaged data.
        raise BrokenImage("damaged", "This picture is damaged or incomplete.") from error

    return facts, upright


def _webp_pixels(file: BinaryIO) -> int:
    """The pixel count a WebP header declares, 0 for anything else. Leaves the file at its start."""
    header = file.read(WEBP_HEADER_BYTES)
    file.seek(0)

    if len(header) < WEBP_HEADER_BYTES or header[:4] != b"RIFF" or header[8:12] != b"WEBP":
        return 0

    chunk = header[12:16]

    if chunk == b"VP8X":
        width = int.from_bytes(header[24:27], "little") + 1
        height = int.from_bytes(header[27:30], "little") + 1
    elif chunk == b"VP8L":
        sizes = int.from_bytes(header[21:25], "little")
        width = (sizes & 0x3FFF) + 1
        height = ((sizes >> 14) & 0x3FFF) + 1
    elif chunk == b"VP8 ":
        width = int.from_bytes(header[26:28], "little") & 0x3FFF
        height = int.from_bytes(header[28:30], "little") & 0x3FFF
    else:
        return 0

    return width * height


def _read_facts(image: Image.Image) -> ImageFacts:
    exif = image.getexif()
    details = exif.get_ifd(EXIF_DETAILS_BLOCK)
    orientation = _orientation(exif.get(EXIF_ORIENTATION))
    # The TIFF reader already reports the size as shown.
    is_swapped = orientation in (5, 6, 7, 8) and image.format != "TIFF"

    return ImageFacts(
        format=image.format or "unknown",
        width=image.height if is_swapped else image.width,
        height=image.width if is_swapped else image.height,
        orientation=orientation,
        taken_local=_taken_local(details.get(EXIF_TAKEN_AT)),
        taken_utc_offset_minutes=_offset_minutes(details.get(EXIF_TAKEN_OFFSET)),
    )


def _shrink(image: Image.Image, max_side: int) -> Image.Image:
    """An RGB copy that fits `max_side`.

    Works in bands, so there is never a second copy of the picture at full size.
    """
    factor = max(1, max(image.size) // max_side)
    band_height = factor * BAND_ROWS
    grey_range = _grey_range(image)
    small = Image.new("RGB", (math.ceil(image.width / factor), math.ceil(image.height / factor)))

    for top in range(0, image.height, band_height):
        bottom = min(top + band_height, image.height)
        band = _flatten(image.crop((0, top, image.width, bottom)), grey_range)
        small.paste(band.reduce(factor), (0, top // factor))

    scale = min(1, max_side / max(image.size))
    target = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    # The last reduced row and column may stand for fewer pixels than the others.
    exact_box = (0, 0, image.width / factor, image.height / factor)

    return small if target == small.size else small.resize(target, box=exact_box)


def _flatten(image: Image.Image, grey_range: tuple[float, float] | None) -> Image.Image:
    """An RGB copy, with transparent parts on white."""
    if grey_range is not None:
        # Converting straight to RGB would cut every value above 255 off to white.
        low, high = grey_range
        scale = 255 / (high - low)
        offset = -low * scale
        exact = image.convert("I").convert("F") if image.mode != "F" else image

        return exact.point(lambda value: value * scale + offset).convert("L").convert("RGB")

    if image.mode not in ("RGBA", "LA", "PA") and "transparency" not in image.info:
        return image.convert("RGB")

    layered = image.convert("RGBA")
    background = Image.new("RGBA", layered.size, "white")

    return Image.alpha_composite(background, layered).convert("RGB")


def _grey_range(image: Image.Image) -> tuple[float, float] | None:
    """The values that stand for black and white, for greyscale with more than 8 bits."""
    if image.mode.startswith("I;16"):
        return 0, HIGHEST_16_BIT

    if image.mode not in ("I", "F"):
        return None

    # These modes do not say what white is, so it follows from the values in use.
    low, high = cast(tuple[float, float], image.getextrema())

    if image.mode == "I" and low >= 0 and 255 < high <= HIGHEST_16_BIT:
        return 0, HIGHEST_16_BIT

    return (low, high) if high > low else (low, low + 1)


def _too_large() -> BrokenImage:
    return BrokenImage("too_large", "This picture is too large to open safely.")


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
