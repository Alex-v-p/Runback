"""A synthetic share with rows as the scanner would make them."""

import shutil
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.core.names import name_key, natural_sort_key
from runback.documents import service
from runback.sources.local import LocalFileSource
from runback.sources.models import Content, Dataset, Entry, Source
from tests.conftest import FIXTURES

FIELD_NOTES = FIXTURES / "mixed-smb/shares/Recordings/2025/Terraria/Run B/Notes/Field notes.pdf"

MEDIA_KINDS = {".png": "image", ".jpg": "image", ".tif": "image", ".pdf": "pdf"}


@dataclass
class Share:
    db: Session
    root: Path
    source: Source
    dataset: Dataset

    def add(self, name: str, data: bytes | Path, *, announce: bool = True) -> Entry:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)

        if isinstance(data, Path):
            shutil.copyfile(data, path)
        else:
            path.write_bytes(data)

        facts = LocalFileSource(self.root).stat(name)
        media_kind = MEDIA_KINDS.get(path.suffix, "other")
        content = self._content(path, media_kind)

        entry = Entry(
            source_id=self.source.id,
            dataset_id=self.dataset.id,
            kind="file",
            name=path.name,
            relative_path=name,
            name_key=name_key(path.name),
            sort_key=natural_sort_key(path.name),
            depth=name.count("/"),
            extension=path.suffix.lstrip("."),
            media_kind=media_kind,
            size_bytes=facts.size_bytes,
            modified_at=facts.modified_at,
            content_id=content.id,
            last_seen_generation=1,
        )
        self.db.add(entry)
        self.db.flush()

        if announce:
            service.on_content_ready(self.db, content, entry)

        self.db.commit()

        return entry

    def _content(self, path: Path, media_kind: str) -> Content:
        """Like the scanner: files with the same bytes share one content, whatever their names."""
        fingerprint = sha256(path.read_bytes()).hexdigest()
        content = self.db.scalars(select(Content).where(Content.fingerprint == fingerprint)).one_or_none()

        if content is None:
            content = Content(
                media_kind=media_kind,
                size_bytes=path.stat().st_size,
                fingerprint=fingerprint,
                fingerprint_kind="full",
            )
            self.db.add(content)
            self.db.flush()

        return content


@pytest.fixture
def share(db: Session, stores: Path) -> Share:
    root = stores / "sources" / "Recordings"
    root.mkdir()

    source = Source(
        key="recordings", display_name="Recordings", root_path="Recordings", origin="demo", health="healthy"
    )
    db.add(source)
    db.flush()

    dataset = Dataset(source_id=source.id, relative_path="", display_name="Loose", health="healthy")
    db.add(dataset)
    db.commit()

    return Share(db, root, source, dataset)


@pytest.fixture
def edge_case_files(tmp_path: Path) -> Callable[[str], Path]:
    from runback.demo.edge_cases_documents import FOLDER, add_documents_and_images

    add_documents_and_images(tmp_path / "edge-cases")

    return lambda name: tmp_path / "edge-cases" / FOLDER / name
