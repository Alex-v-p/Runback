"""Sending a file to the browser: byte ranges, conditional requests and safe headers.

Starlette's own file response opens a path by itself. A recording may only be opened through its
source, and is compared with what the library knows before a byte is sent.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import format_datetime, parsedate_to_datetime
from typing import BinaryIO
from urllib.parse import quote

from fastapi import Request
from starlette.responses import Response, StreamingResponse

from runback.core.errors import AppError

CHUNK_BYTES = 256 * 1024
HEADER_BYTES = 64

DOWNLOAD_TYPE = "application/octet-stream"
# A file can hold anything. If a browser opens one as a page after all, it may not run or load anything.
SAFE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "sandbox; default-src 'none'",
    "Cross-Origin-Resource-Policy": "same-origin",
}

ONE_RANGE = re.compile(r"bytes=([0-9]{0,18})-([0-9]{0,18})", re.IGNORECASE)


@dataclass(frozen=True)
class FileToSend:
    """`etag` without quotes. It must change whenever the bytes do."""

    size_bytes: int
    etag: str
    modified_at: datetime | None
    mime_type: str
    # Given: offered as a download under this name.
    download_name: str | None = None
    cache_control: str = "private, no-cache"


def video_mime_type(file: BinaryIO) -> str | None:
    """Judged by the content, never by the name. None for anything that is not a known video."""
    file.seek(0)
    header = file.read(HEADER_BYTES)

    if header[4:8] == b"ftyp":
        return "video/mp4"

    if header.startswith(b"\x1a\x45\xdf\xa3"):
        return "video/webm" if b"webm" in header else "video/x-matroska"

    return None


def send_file(request: Request, file: BinaryIO, description: FileToSend) -> Response:
    """Answers with the file, a part of it, or "not modified". Takes over `file` and closes it."""
    try:
        response = _respond(request, file, description)
    except BaseException:
        file.close()
        raise

    if not isinstance(response, StreamingResponse):
        file.close()

    return response


def _respond(request: Request, file: BinaryIO, description: FileToSend) -> Response:
    headers = _headers(description)

    if _is_not_modified(request, description):
        return Response(status_code=304, headers=headers)

    size = description.size_bytes
    part = _requested_part(request, description)
    start, end = part or (0, size)
    headers["Content-Length"] = str(end - start)

    if request.method == "HEAD":
        return Response(headers=headers, media_type=description.mime_type)

    if part is not None:
        headers["Content-Range"] = f"bytes {start}-{end - 1}/{size}"

    return StreamingResponse(
        _read_part(file, start, end),
        status_code=200 if part is None else 206,
        headers=headers,
        media_type=description.mime_type,
    )


def _headers(description: FileToSend) -> dict[str, str]:
    headers = {
        **SAFE_HEADERS,
        "Accept-Ranges": "bytes",
        "Cache-Control": description.cache_control,
        "ETag": f'"{description.etag}"',
    }

    if description.modified_at is not None:
        headers["Last-Modified"] = format_datetime(description.modified_at.astimezone(UTC), usegmt=True)

    if description.download_name is not None:
        # Bytes that are not UTF-8 arrive as lone surrogates.
        name = quote(description.download_name.encode("utf-8", "replace"), safe="")
        headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{name}"

    return headers


# ---------------------------------------------------------------- conditional requests (RFC 9110, 13.2)


def _is_not_modified(request: Request, description: FileToSend) -> bool:
    headers = request.headers
    must_match = headers.get("if-match")
    must_not_match = headers.get("if-none-match")
    modified_at = _whole_seconds(description.modified_at)

    if must_match is not None:
        if not _names_etag(must_match, description.etag, weak=False):
            raise _precondition_failed()
    elif modified_at is not None:
        unmodified_since = _parse_date(headers.get("if-unmodified-since"))

        if unmodified_since is not None and modified_at > unmodified_since:
            raise _precondition_failed()

    if must_not_match is not None:
        return _names_etag(must_not_match, description.etag, weak=True)

    modified_since = _parse_date(headers.get("if-modified-since"))

    return modified_at is not None and modified_since is not None and modified_at <= modified_since


def _names_etag(header: str, etag: str, *, weak: bool) -> bool:
    if header.strip() == "*":
        return True

    tags = [tag.strip() for tag in header.split(",")]

    if weak:
        tags = [tag.removeprefix("W/") for tag in tags]

    return f'"{etag}"' in tags


def _precondition_failed() -> AppError:
    return AppError(
        "The file is not the version that was asked for.",
        code="precondition_failed",
        title="The file changed",
        status=412,
    )


def _whole_seconds(moment: datetime | None) -> datetime | None:
    # An HTTP date has no fractions.
    return None if moment is None else moment.astimezone(UTC).replace(microsecond=0)


def _parse_date(header: str | None) -> datetime | None:
    if header is None:
        return None

    try:
        moment = parsedate_to_datetime(header)
    except ValueError:
        return None

    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


# ---------------------------------------------------------------- byte ranges


def _requested_part(request: Request, description: FileToSend) -> tuple[int, int] | None:
    """Start and end (exclusive), or None for the whole file.

    A range that cannot be understood, and a request for several, may be answered with the whole file.
    """
    header = request.headers.get("range")

    if header is None or request.method != "GET" or not _range_still_applies(request, description):
        return None

    found = ONE_RANGE.fullmatch(header.strip())

    if found is None:
        return None

    first, last = found.groups()
    size = description.size_bytes

    if not first:
        if not last:
            return None

        start, end = max(size - int(last), 0), size
    else:
        if last and int(last) < int(first):
            return None

        start, end = int(first), min(int(last) + 1, size) if last else size

    if start >= size:
        raise AppError(
            "The file ends before this position.",
            code="range_not_satisfiable",
            title="Past the end of the file",
            status=416,
            headers={"Content-Range": f"bytes */{size}", "Accept-Ranges": "bytes"},
        )

    return start, end


def _range_still_applies(request: Request, description: FileToSend) -> bool:
    """`If-Range`: a part only fits what the browser has when the file is still the same."""
    condition = request.headers.get("if-range")

    if condition is None:
        return True

    if condition.strip().startswith(('"', "W/")):
        return condition.strip() == f'"{description.etag}"'

    since = _parse_date(condition)

    return since is not None and since == _whole_seconds(description.modified_at)


def _read_part(file: BinaryIO, start: int, end: int) -> Iterator[bytes]:
    with file:
        file.seek(start)
        remaining = end - start

        while remaining > 0:
            chunk = file.read(min(CHUNK_BYTES, remaining))

            if not chunk:
                # Breaks the connection, so that the player does not take this for the end of the video.
                raise OSError("The file ended before its known size")

            remaining -= len(chunk)
            yield chunk
