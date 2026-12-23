"""Recognising the bytes of a file without reading terabytes.

Up to `FULL_LIMIT_BYTES` the whole file is read. Of a larger file, `SAMPLE_COUNT` samples of
`SAMPLE_BYTES` are read, spread evenly from the first byte to the last. Two files with equal samples
are probably, but not certainly, the same: only a full fingerprint may be called an exact duplicate.
"""

import hashlib
from collections.abc import Callable
from dataclasses import dataclass

from runback.sources.contracts import FileSource, FileSourceError
from runback.sources.models import FingerprintKind

FULL_LIMIT_BYTES = 64 * 1024 * 1024
SAMPLE_COUNT = 8
SAMPLE_BYTES = 256 * 1024
READ_BYTES = 1024 * 1024


@dataclass(frozen=True)
class Fingerprint:
    size_bytes: int
    kind: FingerprintKind
    value: str


class FileChangedWhileReading(Exception):
    pass


def take_fingerprint(files: FileSource, path: str, size_bytes: int) -> Fingerprint:
    if size_bytes <= FULL_LIMIT_BYTES:
        return Fingerprint(size_bytes, "full", full_sha256(files, path, size_bytes))

    # The size and the positions are part of the value, so another way of sampling never matches.
    digest = hashlib.sha256(f"sampled:{SAMPLE_COUNT}x{SAMPLE_BYTES}:{size_bytes}".encode())
    last_position = size_bytes - SAMPLE_BYTES

    try:
        with files.open(path) as file:
            for index in range(SAMPLE_COUNT):
                file.seek(last_position * index // (SAMPLE_COUNT - 1))
                sample = file.read(SAMPLE_BYTES)

                if len(sample) != SAMPLE_BYTES:
                    raise FileChangedWhileReading

                digest.update(sample)
    except OSError as error:
        raise FileSourceError("unreadable", path) from error

    return Fingerprint(size_bytes, "sampled", digest.hexdigest())


def full_sha256(
    files: FileSource, path: str, size_bytes: int, on_read: Callable[[int], None] | None = None
) -> str:
    """`on_read` gets the number of bytes read so far, and may raise to stop."""
    digest = hashlib.sha256()
    bytes_read = 0

    try:
        with files.open(path) as file:
            while block := file.read(READ_BYTES):
                digest.update(block)
                bytes_read += len(block)

                if on_read is not None:
                    on_read(bytes_read)
    except OSError as error:
        raise FileSourceError("unreadable", path) from error

    if bytes_read != size_bytes:
        raise FileChangedWhileReading

    return digest.hexdigest()
