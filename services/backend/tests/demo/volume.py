"""Test stand-in for what Docker does with a new demo volume."""

from pathlib import Path


def new_demo_volume(folder: Path) -> Path:
    """An empty folder is not taken for the demo's own: it needs the file that the image brings."""
    (folder / ".runback-demo-volume").touch()

    return folder
