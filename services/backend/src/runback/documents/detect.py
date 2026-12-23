"""What a file is, judged by its first bytes. A name or extension is never trusted."""

from typing import Literal

DetectedType = Literal["png", "jpeg", "gif", "webp", "bmp", "tiff", "pdf"]

HEADER_BYTES = 1024

# Only these are shown inside the app. SVG and HTML are not among them: they can run scripts.
INLINE_MIME_TYPES: dict[DetectedType, str] = {
    "png": "image/png",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "webp": "image/webp",
    "bmp": "image/bmp",
    "pdf": "application/pdf",
}


def detect_type(header: bytes) -> DetectedType | None:
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"

    if header.startswith(b"\xff\xd8\xff"):
        return "jpeg"

    if header.startswith((b"GIF87a", b"GIF89a")):
        return "gif"

    if header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return "webp"

    if header.startswith((b"II*\x00", b"MM\x00*")):
        return "tiff"

    if header.startswith(b"BM") and header[6:10] == b"\0\0\0\0":
        return "bmp"

    # At the very start only: a web page that merely mentions "%PDF-" must not count.
    return "pdf" if header.startswith(b"%PDF-") else None
