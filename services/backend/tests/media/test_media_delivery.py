import io
from datetime import UTC, datetime

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.responses import Response

from runback.api.problems import install_problem_handlers
from runback.media.delivery import FileToSend, send_file, video_mime_type

DATA = bytes(range(256)) * 4
SIZE = len(DATA)
MODIFIED = datetime(2024, 5, 6, 7, 8, 9, 123456, UTC)
HTTP_DATE = "Mon, 06 May 2024 07:08:09 GMT"


class TrackedFile(io.BytesIO):
    pass


@pytest.fixture
def opened() -> list[TrackedFile]:
    return []


@pytest.fixture
def files(opened: list[TrackedFile]) -> TestClient:
    app = FastAPI()
    install_problem_handlers(app)

    @app.api_route("/{size}", methods=["GET", "HEAD"])
    def get_file(size: int, request: Request) -> Response:
        opened.append(TrackedFile(DATA))
        description = FileToSend(size_bytes=size, etag="v1", modified_at=MODIFIED, mime_type="video/mp4")

        return send_file(request, opened[-1], description)

    return TestClient(app)


def get(files: TestClient, **headers: str):
    return files.get(f"/{SIZE}", headers={name.replace("_", "-"): value for name, value in headers.items()})


def test_the_whole_file_says_that_parts_are_possible(files: TestClient):
    answer = get(files)

    assert answer.status_code == 200
    assert answer.content == DATA
    assert answer.headers["accept-ranges"] == "bytes"
    assert answer.headers["content-type"] == "video/mp4"
    assert answer.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in answer.headers["content-security-policy"]


@pytest.mark.parametrize(
    ("header", "start", "end"),
    [
        ("bytes=0-31", 0, 32),
        ("bytes=17-64", 17, 65),
        ("bytes=-24", SIZE - 24, SIZE),
        ("bytes=-999999", 0, SIZE),
        ("bytes=1000-", 1000, SIZE),
        ("bytes=1000-999999", 1000, SIZE),
        ("bytes=0-", 0, SIZE),
    ],
)
def test_a_part(files: TestClient, header: str, start: int, end: int):
    answer = get(files, range=header)

    assert answer.status_code == 206
    assert answer.headers["content-range"] == f"bytes {start}-{end - 1}/{SIZE}"
    assert answer.headers["content-length"] == str(end - start)
    assert answer.content == DATA[start:end]


@pytest.mark.parametrize("header", [f"bytes={SIZE}-", "bytes=9900000-", "bytes=-0"])
def test_a_part_after_the_end(files: TestClient, header: str):
    answer = get(files, range=header)

    assert answer.status_code == 416
    assert answer.headers["content-range"] == f"bytes */{SIZE}"
    assert answer.json()["code"] == "range_not_satisfiable"


@pytest.mark.parametrize("header", ["bytes=9-3", "bytes=-", "bytes=a-b", "lines=0-3", "bytes=0-1,5-6"])
def test_other_ranges_give_the_whole_file(files: TestClient, header: str):
    answer = get(files, range=header)

    assert answer.status_code == 200
    assert answer.content == DATA


@pytest.mark.parametrize(
    "headers",
    [
        {"if_none_match": '"v1"'},
        {"if_none_match": 'W/"v0", W/"v1"'},
        {"if_none_match": "*"},
        {"if_modified_since": HTTP_DATE},
    ],
)
def test_an_unchanged_file_is_not_sent_again(files: TestClient, headers: dict[str, str]):
    answer = get(files, **headers, range="bytes=0-3")

    assert answer.status_code == 304
    assert answer.content == b""
    assert answer.headers["etag"] == '"v1"'


@pytest.mark.parametrize(
    "headers",
    [
        {"if_none_match": '"v0"'},
        # The tag decides when both are there.
        {"if_none_match": '"v0"', "if_modified_since": HTTP_DATE},
        {"if_modified_since": "Mon, 06 May 2024 07:08:08 GMT"},
        {"if_modified_since": "not a date"},
        {"if_match": '"v1"'},
        {"if_unmodified_since": HTTP_DATE},
    ],
)
def test_a_condition_that_holds_gives_the_part(files: TestClient, headers: dict[str, str]):
    assert get(files, **headers, range="bytes=0-3").status_code == 206


@pytest.mark.parametrize(
    "headers",
    [{"if_match": '"v0"'}, {"if_match": 'W/"v1"'}, {"if_unmodified_since": "Mon, 06 May 2024 07:08:08 GMT"}],
)
def test_a_condition_that_fails(files: TestClient, headers: dict[str, str]):
    assert get(files, **headers).status_code == 412


@pytest.mark.parametrize(
    ("condition", "status"),
    [
        ('"v1"', 206),
        (HTTP_DATE, 206),
        ('"v0"', 200),
        ('W/"v1"', 200),
        ("Mon, 06 May 2024 07:08:10 GMT", 200),
    ],
)
def test_a_part_of_another_version_is_never_mixed_in(files: TestClient, condition: str, status: int):
    answer = get(files, range="bytes=0-3", if_range=condition)

    assert answer.status_code == status
    assert answer.content == (DATA[:4] if status == 206 else DATA)


def test_head_gives_the_size_without_the_bytes(files: TestClient, opened: list[TrackedFile]):
    answer = files.head(f"/{SIZE}", headers={"range": "bytes=0-3"})

    assert answer.status_code == 200
    assert answer.headers["content-length"] == str(SIZE)
    assert answer.content == b""
    assert opened[0].closed


def test_the_file_is_always_closed(files: TestClient, opened: list[TrackedFile]):
    get(files)
    get(files, if_none_match='"v1"')
    get(files, range="bytes=99999-")

    assert [file.closed for file in opened] == [True, True, True]


def test_a_file_that_ends_early_breaks_the_connection(files: TestClient):
    with pytest.raises(OSError, match="ended before"):
        files.get(f"/{SIZE + 1}")


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (b"\0\0\0\x20ftypisom", "video/mp4"),
        (b"\x1a\x45\xdf\xa3\x01\0\0\0\0\0\0\x1f\x42\x82\x84webm", "video/webm"),
        (b"\x1a\x45\xdf\xa3\x01\0\0\0\0\0\0\x1f\x42\x82\x88matroska", "video/x-matroska"),
        (b"<!doctype html><script>", None),
        (b"#EXTM3U\n", None),
        (b"<svg xmlns=", None),
        (b"", None),
    ],
)
def test_the_type_comes_from_the_content(header: bytes, expected: str | None):
    assert video_mime_type(io.BytesIO(header)) == expected
