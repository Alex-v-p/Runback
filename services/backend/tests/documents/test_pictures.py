"""Decoding single pictures, in the limited process the jobs use."""

import struct
from pathlib import Path

import pytest
from PIL import Image

from runback.documents import tools
from runback.documents.picture_process import read_picture
from runback.documents.pictures import BrokenImage, ImageFacts

EXIF_ORIENTATION = 0x0112


def _pixel(picture: Image.Image, x: int, y: int) -> tuple[int, ...]:
    value = picture.getpixel((x, y))
    assert isinstance(value, tuple)

    return value


def _read(path: Path, *, max_side: int = 480) -> tuple[ImageFacts, Image.Image]:
    facts, small_copy = read_picture(path, max_side=max_side, workdir=path.parent)

    return facts, Image.open(small_copy)


@pytest.mark.parametrize("name", ["turned.jpg", "turned.tif"])
def test_a_turned_picture_is_measured_and_drawn_upright(tmp_path, name):
    stored = Image.new("RGB", (320, 180), "navy")
    # Top left as stored is top right after a quarter turn to the right.
    stored.paste("orange", (0, 0, 80, 60))
    exif = Image.Exif()
    exif[EXIF_ORIENTATION] = 6
    stored.save(tmp_path / name, exif=exif)

    facts, picture = _read(tmp_path / name)

    assert (facts.width, facts.height, facts.orientation) == (180, 320, 6)
    assert picture.size == (180, 320)
    red, _green, blue = _pixel(picture, 170, 10)
    assert red > blue


@pytest.mark.parametrize("name", ["scan.png", "scan.tif"])
def test_16_bit_greyscale_keeps_its_shades(tmp_path, name):
    row = struct.pack("<300H", *[5_000] * 150, *[50_000] * 150)
    scan = Image.frombytes("I;16", (300, 200), row * 200)
    scan.save(tmp_path / name)

    _facts, picture = _read(tmp_path / name)

    assert _pixel(picture, 10, 10)[0] == pytest.approx(5_000 / 257, abs=2)
    assert _pixel(picture, 290, 10)[0] == pytest.approx(50_000 / 257, abs=2)


def test_transparent_parts_become_white_also_when_scaled_down(tmp_path):
    picture = Image.new("RGBA", (3000, 2000), (0, 0, 0, 0))
    picture.paste((255, 0, 0, 255), (1500, 0, 3000, 2000))
    picture.save(tmp_path / "logo.png")

    facts, small = _read(tmp_path / "logo.png")

    assert (facts.width, facts.height, small.size) == (3000, 2000, (480, 320))
    assert _pixel(small, 10, 310) == (255, 255, 255)
    assert _pixel(small, 470, 310) == (255, 0, 0)


def test_a_small_file_with_a_huge_picture_stays_within_the_memory_limit(tmp_path):
    # 79 million pixels of 4 bytes, just under the pixel limit, in a file of a few hundred KB.
    Image.new("RGBA", (8900, 8900), "navy").save(tmp_path / "huge.png", compress_level=1)

    facts, small = _read(tmp_path / "huge.png")

    assert (facts.width, small.size) == (8900, (480, 480))


def test_a_picture_over_the_pixel_limit_is_refused(tmp_path):
    Image.new("1", (9000, 9000)).save(tmp_path / "bomb.png")

    with pytest.raises(BrokenImage) as refused:
        _read(tmp_path / "bomb.png")

    assert refused.value.code == "too_large"


def test_a_picture_that_needs_too_much_memory_is_not_called_damaged(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "MEMORY_LIMIT_BYTES", 300 * 1024 * 1024)
    Image.new("RGBA", (8900, 8900), "navy").save(tmp_path / "huge.png", compress_level=1)

    with pytest.raises(BrokenImage) as refused:
        _read(tmp_path / "huge.png")

    assert refused.value.code in ("too_large", "stopped")


def test_a_reader_that_was_killed_did_not_judge_the_file(tmp_path):
    with pytest.raises(tools.ToolStopped):
        tools.run_limited(["sh", "-c", "kill -9 $$"], workdir=tmp_path, timeout_seconds=5)


@pytest.mark.parametrize("lossless", [False, True])
def test_a_large_webp_within_its_limit_opens_under_the_memory_limit(tmp_path, lossless):
    picture = Image.new("RGB", (5600, 5700), "navy")
    picture.save(tmp_path / "large.webp", lossless=lossless)

    facts, _clean_copy = read_picture(tmp_path / "large.webp", max_side=480, workdir=tmp_path)

    assert (facts.width, facts.height) == (5600, 5700)


@pytest.mark.parametrize(
    ("mode", "options"), [("RGB", {}), ("RGB", {"lossless": True}), ("RGBA", {})], ids=["VP8", "VP8L", "VP8X"]
)
def test_a_webp_that_would_not_fit_in_memory_is_too_large_and_not_damaged(tmp_path, mode, options):
    color = (0, 0, 128, 100) if mode == "RGBA" else "navy"
    Image.new(mode, (8900, 8900), color).save(tmp_path / "huge.webp", **options)

    with pytest.raises(BrokenImage) as refused:
        read_picture(tmp_path / "huge.webp", max_side=480, workdir=tmp_path)

    assert refused.value.code == "too_large"
