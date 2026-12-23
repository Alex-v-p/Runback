"""What a file claims to be, by its name. Whether it really is one shows when it is opened."""

from pathlib import PurePosixPath

from runback.core.enums import MediaKind

VIDEO_EXTENSIONS = frozenset(
    [
        "3gp",
        "avi",
        "flv",
        "m2ts",
        "m4v",
        "mkv",
        "mov",
        "mp4",
        "mpeg",
        "mpg",
        "mts",
        "ogv",
        "ts",
        "webm",
        "wmv",
    ],
)
IMAGE_EXTENSIONS = frozenset(
    ["avif", "bmp", "gif", "heic", "heif", "jpeg", "jpg", "png", "tif", "tiff", "webp"]
)


def extension_of(name: str) -> str | None:
    """Lower case, without the dot."""
    return PurePosixPath(name).suffix[1:].casefold() or None


def media_kind_of(name: str) -> MediaKind:
    extension = extension_of(name)

    if extension in VIDEO_EXTENSIONS:
        return "video"

    if extension in IMAGE_EXTENSIONS:
        return "image"

    return "pdf" if extension == "pdf" else "other"
