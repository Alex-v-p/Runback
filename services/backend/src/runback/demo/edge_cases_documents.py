"""The documents and images of the synthetic edge-case library.

The library builder calls `add_documents_and_images` with its staging folder, never with a folder
of real recordings. The file-permission and offline cases are made by the tests themselves.
"""

import io
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader, PdfWriter

FOLDER = Path("Recordings") / "2025" / "Edge cases"

# Printed into the pictures, so that text recognition has something fair to read.
IMAGE_TEXT = "THE AMBER COMPASS IS IN THE CHEST"
SCANNED_PAGE_TEXT = "THE SILVER KEY IS UNDER THE BRIDGE"

LOCKED_PDF_PASSWORD = "synthetic-example"
FIXED_TIME = time.gmtime(1_735_689_600)

SCRIPT_PAGE = b"<!DOCTYPE html><html><body><script>alert('synthetic')</script></body></html>\n"
SCRIPT_PICTURE = (
    b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
    b"<script>alert('synthetic')</script></svg>\n"
)


def add_documents_and_images(sources_root: Path) -> list[Path]:
    """Writes the files below `sources_root` and returns their paths relative to it."""
    scanned = _scanned_pdf()
    files = {
        "Images/Rotated photo.jpg": _rotated_photo(),
        "Images/Printed note.png": _png(_printed(IMAGE_TEXT)),
        "Images/Corrupt picture.jpg": _rotated_photo()[:300],
        "Images/Empty picture.png": b"",
        "Images/Not a picture.png": SCRIPT_PAGE,
        "Images/Script drawing.svg": SCRIPT_PICTURE,
        **{f"Images/Sequence/frame-{number}.png": _png(_printed(str(number))) for number in (1, 2, 10)},
        "Documents/Scanned map.pdf": scanned,
        "Documents/Locked diary.pdf": _locked(scanned),
        "Documents/Damaged journal.pdf": scanned[:200],
        "Documents/Empty journal.pdf": b"",
        "Documents/Web page.pdf": SCRIPT_PAGE,
    }
    written = []

    for name, data in files.items():
        relative_path = FOLDER / name
        target = sources_root / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        written.append(relative_path)

    return written


def _printed(text: str) -> Image.Image:
    font = ImageFont.load_default(size=48)
    image = Image.new("RGB", (1200, 300), "white")
    ImageDraw.Draw(image).text((40, 120), text, fill="black", font=font)

    return image


def _png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "PNG")

    return buffer.getvalue()


def _rotated_photo() -> bytes:
    """Stored 320 by 180, tagged to be shown turned a quarter: 180 by 320."""
    image = Image.new("RGB", (320, 180), "navy")
    ImageDraw.Draw(image).rectangle((0, 0, 80, 40), fill="orange")

    exif = Image.Exif()
    exif[0x0112] = 6
    exif.get_ifd(0x8769)[0x9003] = "2025:03:14 21:05:09"

    buffer = io.BytesIO()
    image.save(buffer, "JPEG", exif=exif)

    return buffer.getvalue()


def _scanned_pdf() -> bytes:
    """Two pages that are only pictures: one with printed text, one blank."""
    blank = Image.new("RGB", (1200, 300), "white")
    buffer = io.BytesIO()
    _printed(SCANNED_PAGE_TEXT).save(
        buffer,
        "PDF",
        save_all=True,
        append_images=[blank],
        resolution=150,
        creationDate=FIXED_TIME,
        modDate=FIXED_TIME,
    )

    return buffer.getvalue()


def _locked(data: bytes) -> bytes:
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(data)))
    # RC4: the only cipher pypdf writes without an extra package. Nothing here is secret.
    writer.encrypt(LOCKED_PDF_PASSWORD, algorithm="RC4-128")

    buffer = io.BytesIO()
    writer.write(buffer)

    return buffer.getvalue()
