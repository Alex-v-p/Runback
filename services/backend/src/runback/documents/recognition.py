"""Reading printed text from a picture with Tesseract. Works on any image file, with AI off."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from runback.documents.picture_process import read_picture
from runback.documents.pictures import BrokenImage
from runback.documents.tools import run_limited

TIMEOUT_SECONDS = 180
# Larger pictures are scaled down first: recognition time grows with the pixel count.
LONGEST_SIDE = 4000


class RecognitionSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="RUNBACK_OCR_", frozen=True)

    # Tesseract language codes joined with "+". The image only ships English.
    languages: str = Field(default="eng", pattern=r"^[A-Za-z_]+(\+[A-Za-z_]+)*$")


@lru_cache
def get_recognition_settings() -> RecognitionSettings:
    return RecognitionSettings()


def recognise_text(image_path: Path, *, workdir: Path) -> str:
    """The text found in the image, '' when there is none.

    Raises `BrokenImage`, or one of the errors of `documents.tools`. Never writes beside the image:
    Tesseract gets a cleaned copy in `workdir`, so it never parses the original file itself.
    """
    _facts, copy = read_picture(image_path, max_side=LONGEST_SIDE, workdir=workdir)
    output = run_limited(
        ["tesseract", str(copy), "stdout", "-l", get_recognition_settings().languages],
        workdir=workdir,
        timeout_seconds=TIMEOUT_SECONDS,
    )
    lines = (" ".join(line.split()) for line in output.replace("\0", "").split("\n"))
    text = "\n".join(line for line in lines if line)

    # Specks and borders come out as punctuation alone.
    return text if any(character.isalnum() for character in text) else ""


__all__ = ["BrokenImage", "get_recognition_settings", "recognise_text"]
